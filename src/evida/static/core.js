"use strict";
const $ = (s, el = document) => el.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
};
const keep = (xs) => xs.filter((x) => x !== null && x !== undefined);
const setMain = (...nodes) => $("#main").replaceChildren(...keep(nodes));
// Keep the sidebar scroll position across re-renders (replaceChildren resets it).
const setSide = (...nodes) => { const s = $("#side"), y = s.scrollTop; s.replaceChildren(...keep(nodes)); s.scrollTop = y; };
const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");

// Automatically prefixes /p/<slug> in Hub mode and adds X-Evida: 1 on POST requests (CSRF protection).
const apiUrl = (path) => (state.hubMode && state.projectSlug && path.startsWith("/api/") && !path.startsWith("/api/hub/")
  ? `/p/${encodeURIComponent(state.projectSlug)}${path}`
  : path);

const api = async (path, opts = {}) => {
  const url = apiUrl(path);
  const headers = { ...(opts.headers || {}) };
  if (opts.method && opts.method.toUpperCase() !== "GET") {
    headers["X-Evida"] = "1";
    if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  }
  const r = await fetch(url, { ...opts, headers });
  if (!r.ok) {
    const j = await r.json().catch(() => null);
    throw new Error(j?.error || `HTTP ${r.status}`);
  }
  return r.json();
};

const routeHref = (sub) => (state.hubMode && state.projectSlug
  ? `#/p/${encodeURIComponent(state.projectSlug)}/${sub}`
  : `#/${sub}`);

// ---------- safe zero-dependency offline Markdown renderer (no raw HTML -> no XSS) ----------
const escHtml = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
// Resolve a relative .md link against the current doc name ("a/b" + "../c.md#x" -> "a/c"); null if it escapes docs/.
function resolveDocLink(href, base) {
  const path = href.replace(/#.*$/, "").replace(/\.md$/i, "");
  const parts = String(base || "").split("/").slice(0, -1);
  for (const seg of path.split("/")) {
    if (seg === "..") { if (!parts.length) return null; parts.pop(); } else if (seg && seg !== ".") parts.push(seg);
  }
  return parts.length ? parts.join("/") : null;
}
function mdInline(s, base) {
  let out = escHtml(s);
  const codes = [];
  out = out.replace(/`([^`]+)`/g, (_, c) => { codes.push(`<code>${c}</code>`); return `\u0000C${codes.length - 1}\u0000`; });
  out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => {
    if (/^(https?:|#|\/)/i.test(href)) {
      return `<a href="${href}"${/^https?:/i.test(href) ? ' target="_blank" rel="noopener noreferrer"' : ""}>${label}</a>`;
    }
    const doc = /\.md(#.*)?$/i.test(href) ? resolveDocLink(href, base) : null;
    if (doc) return `<a href="${routeHref("docs/" + doc.split("/").map(encodeURIComponent).join("/"))}">${label}</a>`;
    return `<span>${label}</span>`;
  });
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, "$1<em>$2</em>");
  out = out.replace(/\u0000C(\d+)\u0000/g, (_, i) => codes[+i]);
  return out;
}
const LI_RE = /^(\s*)([-*+]|\d+\.)\s+(.*)$/;
// Nested lists: a deeper indent opens a child list inside the previous <li>.
function mdList(lines, i, inline) {
  const indent = lines[i].match(LI_RE)[1].length;
  const tag = /\d/.test(lines[i].match(LI_RE)[2]) ? "ol" : "ul";
  let html = `<${tag}>`;
  while (i < lines.length) {
    const m = lines[i].match(LI_RE);
    if (!m || m[1].length < indent || (m[1].length === indent && /\d/.test(m[2]) !== (tag === "ol"))) break;
    if (m[1].length > indent) {
      const [sub, ni] = mdList(lines, i, inline);
      html = html.replace(/<\/li>$/, sub + "</li>");
      i = ni;
      continue;
    }
    html += `<li>${inline(m[3])}</li>`;
    i++;
  }
  return [html + `</${tag}>`, i];
}
function renderMarkdown(text, baseDocName) {
  const mdInl = (x) => mdInline(x, baseDocName ?? state.currentDoc);
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^```/.test(line)) {
      const buf = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) { buf.push(lines[i]); i++; }
      i++;
      out.push(`<pre><code>${escHtml(buf.join("\n"))}</code></pre>`);
      continue;
    }
    if (!line.trim()) { i++; continue; }
    const hm = line.match(/^(#{1,6})\s+(.*)$/);
    if (hm) { out.push(`<h${hm[1].length}>${mdInl(hm[2])}</h${hm[1].length}>`); i++; continue; }
    if (/^(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { out.push("<hr>"); i++; continue; }
    if (/^>\s?/.test(line)) {
      const buf = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) { buf.push(lines[i].replace(/^>\s?/, "")); i++; }
      out.push(`<blockquote>${buf.map(mdInl).join("<br>")}</blockquote>`);
      continue;
    }
    // Pipe tables: header | separator | body (respect escaped \| and pipes inside `code`)
    if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
      const splitRow = (r) => {
        const s = r.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "");
        const cells = [];
        let cur = "", inCode = false;
        for (let k = 0; k < s.length; k++) {
          const ch = s[k];
          if (ch === "\\" && s[k + 1] === "|" && !inCode) { cur += "|"; k++; }
          else if (ch === "`") { inCode = !inCode; cur += ch; }
          else if (ch === "|" && !inCode) { cells.push(cur.trim()); cur = ""; }
          else cur += ch;
        }
        cells.push(cur.trim());
        return cells;
      };
      const head = splitRow(line);
      i += 2;
      const body = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) { body.push(splitRow(lines[i])); i++; }
      out.push(`<div class="table-wrap"><table><thead><tr>${head.map((c) => `<th>${mdInl(c)}</th>`).join("")}</tr></thead><tbody>${
        body.map((r) => `<tr>${head.map((_, j) => `<td>${mdInl(r[j] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    if (LI_RE.test(line)) {
      const [html, ni] = mdList(lines, i, mdInl);
      out.push(html);
      i = ni;
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|```|>\s?|\s*[-*+]\s|\s*\d+\.\s|-{3,}$)/.test(lines[i])) {
      para.push(lines[i]); i++;
    }
    out.push(`<p>${mdInl(para.join(" "))}</p>`);
  }
  return out.join("\n");
}
const md = (text, baseDocName) => { const d = el("div", { class: "md" }); d.innerHTML = renderMarkdown(text, baseDocName); return d; };

// ---------- formatting & proper 3-way comparator ----------
const cmp = (a, b) => {
  if (a === b) return 0;
  if (a === null || a === undefined) return 1;
  if (b === null || b === undefined) return -1;
  if (typeof a === "number" && typeof b === "number") return a < b ? -1 : 1;
  const sa = String(a), sb = String(b);
  return sa < sb ? -1 : sa > sb ? 1 : 0;
};
const fmt = (v) => {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return String(v);
    const a = Math.abs(v);
    if (a >= 1e6) return v.toExponential(2);
    if (a >= 100) return v.toFixed(1);
    if (a >= 0.01) return v.toFixed(3);
    return String(Number(v.toPrecision(3)));
  }
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
};
const isLowerBetter = (name) => /(loss|err|error|mae|mse|rmse|perplex|wer|cer|latency|elapsed)/i.test(String(name || ""));
const fmtDelta = (d, metricName) => {
  if (d === null || d === undefined || typeof d !== "number") return null;
  const sign = d > 0 ? "+" : "";
  const good = metricName && isLowerBetter(metricName) ? d < 0 : d > 0;
  const cls = d === 0 ? "delta-zero" : good ? "delta-pos" : "delta-neg";
  return el("span", { class: cls }, `(${sign}${fmt(d)})`);
};
const dur = (s) => s == null ? "—" : s < 60 ? `${s.toFixed(0)} ${t("unitS")}` : s < 3600 ? `${(s / 60).toFixed(1)} ${t("unitMin")}` : `${(s / 3600).toFixed(1)} ${t("unitH")}`;
const flatten = (o, p = "", out = {}) => {
  for (const [k, v] of Object.entries(o || {})) {
    const key = p ? `${p}.${k}` : k;
    if (v && typeof v === "object" && !Array.isArray(v)) flatten(v, key, out); else out[key] = v;
  }
  return out;
};

// ---------- theme ----------
const setTheme = (t) => { if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };
try { setTheme(localStorage.getItem("theme")); } catch {}
const isDark = () => getComputedStyle(document.documentElement).colorScheme.includes("dark");

// ---------- status & verdict ----------
const STATUS = {
  ok: ["good", "✓"], failed: ["critical", "✕"],
  running: ["warning", "●"], incomplete: ["serious", "!"], partial: ["accent", "◐"],
};
const statusBadge = (s) => {
  const [c, icon] = STATUS[s] || ["serious", "?"];
  const label = STATUS[s] ? t("st_" + s) : s;
  return el("span", { class: "badge" }, el("span", { class: "dot", style: `background:var(--${c})` }), `${icon} ${label}`);
};
const verdictBadge = (v) => {
  if (!v) return null;
  const known = ["accepted", "rejected", "closed", "shipped"].includes(v);
  return el("span", { class: `verdict verdict-${known ? v : "closed"}` }, known ? t("vd_" + v) : v);
};

// ---------- tooltip ----------
const tip = $("#tooltip");
const showTip = (e, nodes) => {
  tip.replaceChildren(...nodes); tip.style.display = "block";
  const r = tip.getBoundingClientRect();
  let x = e.clientX + 14, y = e.clientY + 14;
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = e.clientY - r.height - 14;
  x = Math.max(8, Math.min(x, innerWidth - r.width - 8));
  y = Math.max(8, Math.min(y, innerHeight - r.height - 8));
  tip.style.left = x + "px"; tip.style.top = y + "px";
};
const hideTip = () => { tip.style.display = "none"; };
addEventListener("scroll", hideTip, true);
addEventListener("blur", hideTip);
addEventListener("pointerdown", (e) => { if (e.pointerType === "touch") setTimeout(hideTip, 2500); });

// ---------- sequential ramp ----------
const RAMP = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5",
  "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b"];
const hex2rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const rampColor = (tval) => {
  const ramp = isDark() ? [...RAMP].reverse().slice(0, 11) : RAMP;
  const x = Math.max(0, Math.min(1, tval)) * (ramp.length - 1), i = Math.floor(x), f = x - i;
  const a = hex2rgb(ramp[i]), b = hex2rgb(ramp[Math.min(i + 1, ramp.length - 1)]);
  const c = a.map((v, k) => Math.round(v + (b[k] - v) * f));
  const lum = (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255;
  return { bg: `rgb(${c.join(",")})`, fg: lum > 0.55 ? "#0b0b0b" : "#ffffff" };
};

// ---------- config, storage, global state, navigation guard, live timer ----------
let CFG = { title: "evida", lang: "en", sync_label: null, has_docs: false, runs: "runs", summary_cols: [] };
const t = (k, ...a) => { const v = (I18N[CFG.lang] || I18N.en)[k] ?? I18N.en[k] ?? k; return typeof v === "function" ? v(...a) : v; };
const skey = (k) => (state.hubMode && state.projectSlug ? `evida:p:${state.projectSlug}:${k}` : `evida:${CFG.runs}:${k}`);
const sget = (k, d) => { try { return JSON.parse(localStorage.getItem(skey(k))) ?? d; } catch { return d; } };
const sset = (k, v) => { try { localStorage.setItem(skey(k), JSON.stringify(v)); } catch {} };

const state = {
  runs: [], docs: [], datasets: null, selected: new Set(), navGen: 0, liveTimer: null,
  hubMode: false, projectSlug: null, hubProjects: [], currentDoc: null,
  sideFilter: "", runsView: {}, dataFilter: "",
};
const saveSel = () => sset("cmp", [...state.selected]);
const clearLivePoll = () => { if (state.liveTimer) { clearInterval(state.liveTimer); state.liveTimer = null; } };
const setLivePoll = (fn, ms = 3000) => { clearLivePoll(); state.liveTimer = setInterval(fn, ms); };
async function loadRuns() { state.runs = await api("/api/runs"); }
function showToast(node, ms = 3000) {
  const toast = el("div", { class: "toast" }, el("div", { class: "toast-body" }, node),
    el("button", { class: "toast-close", "aria-label": t("close"), onclick: () => toast.remove() }, "×"));
  $("#toasts").append(toast);
  setTimeout(() => toast.remove(), ms);
}
const copyText = (str) => navigator.clipboard.writeText(str).then(() => showToast(t("copied")), () => showToast(t("error")));
