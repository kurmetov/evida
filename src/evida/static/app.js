"use strict";

// ---------- Docs (supports nested folders like docs/experiments/E1.md) ----------
const RUN_ID_RE = /\b\d{8}-\d{6}_[\w.-]+\b/g;
const safeDecode = (s) => { try { return decodeURIComponent(s); } catch { return s; } };
const docHref = (name) => routeHref(`docs/${name.split("/").map(encodeURIComponent).join("/")}`);

// Turn known run ids in rendered markdown into links with a status badge (skips text already inside <a>).
function linkRunIds(root, byId) {
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  for (let n = w.nextNode(); n; n = w.nextNode()) if (!n.parentElement.closest("a") && n.nodeValue.search(RUN_ID_RE) >= 0) nodes.push(n);
  for (const n of nodes) {
    const frag = document.createDocumentFragment();
    let last = 0;
    for (const m of n.nodeValue.matchAll(RUN_ID_RE)) {
      const r = byId.get(m[0]);
      if (!r) continue;
      frag.append(n.nodeValue.slice(last, m.index),
        el("a", { href: routeHref(`run/${encodeURIComponent(m[0])}`), class: "mono doc-link-run" }, m[0]), " ", statusBadge(r.status));
      last = m.index + m[0].length;
    }
    if (!last) continue;
    frag.append(n.nodeValue.slice(last));
    n.replaceWith(frag);
  }
}

function downloadMdHref(params) {
  return apiUrl(`/api/docs/download?${qs(params)}`);
}

async function pageDocsBundle(group, gen) {
  const bundle = await api(`/api/docs/all${group ? `?${qs({ group })}` : ""}`);
  if (gen !== state.navGen) return;
  if (!state.runs.length) { try { await loadRuns(); } catch {} if (gen !== state.navGen) return; }
  const byId = new Map(state.runs.map((r) => [r.run_id, r]));
  const docs = bundle.docs || [];
  const heading = group === "experiments" ? t("allExpDocs") : (group ? group : t("allProjectDocs"));

  const qIn = el("input", { type: "search", placeholder: t("filterDocsText"), style: "width:280px" });
  const countEl = el("span", { class: "sub", style: "margin:0" });
  const listBox = el("div", { style: "display:flex;flex-direction:column;gap:12px" });
  const dlShownBtn = el("button", { hidden: true }, `↓ ${t("downloadShownMd")}`);
  const dlAllLink = el("a", { class: "btn primary", href: downloadMdHref(group ? { group } : {}), download: "" }, `↓ ${t("downloadAllMd")}`);

  let shownDocs = docs;
  const items = docs.map((d) => {
    const body = md(d.text.replace(/^\s*#\s+.*\n?/, ""), d.name);
    linkRunIds(body, byId);
    const stop = (e) => e.stopPropagation();
    const openA = el("a", { href: docHref(d.name), class: "btn btn-sm", onclick: stop }, t("openDoc"));
    const dlA = el("a", { href: downloadMdHref({ name: d.name }), download: "", class: "btn btn-sm", onclick: stop }, `↓ ${t("downloadMd")}`);
    const det = el("details", { class: "card pad card-details", open: true },
      el("summary", { style: "display:flex;align-items:center;gap:8px;flex-wrap:wrap" },
        el("span", { style: "flex:1;min-width:200px" },
          el("b", {}, d.title || d.name), " ",
          el("span", { class: "mono", style: "color:var(--text-muted);font-size:12px;font-weight:400" }, d.path)),
        openA, dlA),
      el("div", { style: "margin-top:12px" }, body));
    const hay = `${d.title} ${d.name} ${d.path} ${d.text}`.toLowerCase();
    return { d, det, hay };
  });

  const applyFilter = () => {
    const q = qIn.value.trim().toLowerCase();
    const visible = [];
    shownDocs = [];
    for (const it of items) {
      if (!q || it.hay.includes(q)) { visible.push(it.det); shownDocs.push(it.d); }
    }
    countEl.textContent = `${shownDocs.length} / ${docs.length}`;
    dlShownBtn.hidden = !q || !shownDocs.length;
    listBox.replaceChildren(...(visible.length ? visible : [el("div", { class: "empty" }, t("noMatch"))]));
  };

  dlShownBtn.onclick = () => {
    const mdOut = shownDocs.map((d) => `<!-- ${d.path} -->\n\n${d.text.trim()}`).join("\n\n---\n\n") + "\n";
    const a = el("a", { href: URL.createObjectURL(new Blob([mdOut], { type: "text/markdown;charset=utf-8" })), download: `${CFG.title || "evida"}-${group || "docs"}-filtered.md` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  };
  const expandBtn = el("button", { onclick: () => items.forEach((it) => { it.det.open = true; }) }, t("expandAll"));
  const collapseBtn = el("button", { onclick: () => items.forEach((it) => { it.det.open = false; }) }, t("collapseAll"));

  qIn.oninput = applyFilter;
  applyFilter();

  setMain(
    el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:8px" },
      el("h1", { style: "margin:0" }, `${heading} (${docs.length})`),
      dlAllLink),
    el("div", { class: "toolbar" }, qIn, countEl, expandBtn, collapseBtn, dlShownBtn),
    docs.length ? listBox : el("div", { class: "empty" }, t("noDocs")),
  );
}

async function pageDocs(name, gen) {
  const isBundle = name === "__all__" || (name && name.startsWith("__all__/"));
  if (!state.docs.length || (name && !isBundle && !state.docs.some((d) => d.name === name))) {
    state.docs = await api("/api/docs");
    if (gen !== state.navGen) return;
  }
  name = name || state.docs[0]?.name;
  const expCount = state.docs.filter((d) => d.group === "experiments" || d.name.startsWith("experiments/")).length;
  const filterIn = el("input", { type: "search", class: "side-filter", placeholder: t("filterSidebar"), value: state.sideFilter });
  const list = el("div");
  const renderList = () => {
    const q = state.sideFilter.trim().toLowerCase();
    const groups = new Map();
    for (const d of state.docs) {
      if (q && !d.title.toLowerCase().includes(q) && !d.name.toLowerCase().includes(q)) continue;
      const g = d.group || "";
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(d);
    }
    const nodes = [];
    if (!q && state.docs.length) {
      nodes.push(el("h4", {}, t("docsBundle")));
      if (expCount) {
        nodes.push(el("a", { href: routeHref("docs/__all__/experiments"), class: name === "__all__/experiments" ? "active" : "" },
          el("span", {}, t("allExpDocs")), el("span", { class: "count" }, expCount)));
      }
      nodes.push(el("a", { href: routeHref("docs/__all__"), class: name === "__all__" ? "active" : "" },
        el("span", {}, t("allProjectDocs")), el("span", { class: "count" }, state.docs.length)));
    }
    for (const [g, docs] of groups) {
      nodes.push(el("h4", {}, g ? g.split("/").pop().replace(/[_-]+/g, " ") : t("navDocs")));
      for (const d of docs) nodes.push(el("a", { href: docHref(d.name), class: d.name === name ? "active" : "" }, el("span", {}, d.title)));
    }
    list.replaceChildren(...(nodes.length ? nodes : [el("div", { class: "empty" }, t("noMatch"))]));
  };
  filterIn.oninput = () => { state.sideFilter = filterIn.value; renderList(); };
  renderList();
  setSide(filterIn, list);
  if (isBundle) {
    const grp = name === "__all__" ? "" : name.slice("__all__/".length);
    return pageDocsBundle(grp, gen);
  }
  if (!name) return setMain(el("div", { class: "empty" }, t("noDocs")));
  const d = await api(`/api/doc/${name.split("/").map(encodeURIComponent).join("/")}`);
  if (gen !== state.navGen) return;
  state.currentDoc = d.name;
  if (!state.runs.length) { try { await loadRuns(); } catch {} if (gen !== state.navGen) return; }
  const byId = new Map(state.runs.map((r) => [r.run_id, r]));
  const mentioned = [...new Set(d.text.match(RUN_ID_RE) || [])].filter((id) => byId.has(id));
  const counts = {};
  for (const id of mentioned) counts[byId.get(id).status] = (counts[byId.get(id).status] || 0) + 1;
  const title = state.docs.find((x) => x.name === d.name)?.title;
  const body = md(d.text.replace(/^\s*#\s+.*\n?/, ""), d.name);
  linkRunIds(body, byId);
  setMain(
    el("div", { style: "display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap" },
      el("div", {}, el("h1", {}, title || d.name), el("div", { class: "sub mono" }, d.path)),
      el("a", { class: "btn", href: downloadMdHref({ name: d.name }), download: "" }, `↓ ${t("downloadMd")}`)),
    mentioned.length ? el("div", { class: "toolbar" }, el("span", { class: "sub", style: "margin:0" }, `${t("runsInDoc")}: ${mentioned.length}`),
      ...Object.entries(counts).map(([st, n]) => el("span", {}, statusBadge(st), ` ${n}`))) : null,
    el("div", { class: "card pad" }, body),
  );
}

let loadedProjectSlug = null;

function applyProjectHeader() {
  document.documentElement.lang = CFG.lang;
  $("#lang-btn").textContent = CFG.lang.toUpperCase();
  const nav = $("#project-nav");
  if (state.hubMode && !state.projectSlug) {
    document.title = "evida · Hub";
    $("#brand").setAttribute("href", "#/hub");
    $("#brand-text").replaceChildren("evida", " ", el("span", { class: "brand-sub" }, "· hub"));
    nav.hidden = true;
    $("#sync").hidden = true;
    return;
  }
  document.title = CFG.title;
  $("#brand").setAttribute("href", state.hubMode ? "#/hub" : "#/runs");
  $("#brand-text").replaceChildren(...keep([
    state.hubMode ? "evida" : CFG.title,
    state.hubMode ? null : " ",
    state.hubMode ? null : el("span", { class: "brand-sub" }, "· evida"),
  ]));
  nav.hidden = false;
  document.querySelectorAll("#project-nav a").forEach((a) => {
    a.setAttribute("href", routeHref(a.dataset.nav));
    a.textContent = t(a.dataset.i18n);
  });
  $("#nav-docs").hidden = !CFG.has_docs;
  if (CFG.sync_label) { $("#sync").hidden = false; $("#sync").textContent = `⟳ ${CFG.sync_label}`; }
  else { $("#sync").hidden = true; }
}

// Saved UI language beats both the Hub's and the project's configured one.
const langPref = () => { try { const l = localStorage.getItem("lang"); return l === "en" || l === "ru" ? l : null; } catch { return null; } };
let HUB_CFG = null;
let lastRouteKey = null;

// Returns false when the project is unknown (already redirected to the Hub).
async function ensureProjectLoaded(slug, gen) {
  if (!state.hubMode) return true;
  if (!state.hubProjects.some((p) => p.slug === slug)) {
    state.hubProjects = await api("/api/hub/projects");
    if (gen !== state.navGen) return false;
  }
  if (!state.hubProjects.some((p) => p.slug === slug)) {
    state.projectSlug = null;
    showToast(`${t("hubNotFound")}: ${slug}`, 5000);
    location.hash = "#/hub";
    return false;
  }
  state.projectSlug = slug;
  refreshProjectSwitcher();
  if (loadedProjectSlug !== slug) {
    state.datasets = null; state.docs = []; state.runs = [];
    state.sideFilter = ""; state.dataFilter = ""; state.runsView = {};
    CFG = { ...HUB_CFG, ...(await api("/api/config")) };
    if (gen !== state.navGen) return false;
    CFG.lang = langPref() || CFG.lang;
    loadedProjectSlug = slug;
    state.selected = new Set(sget("cmp", []));
  }
  applyProjectHeader();
  return true;
}

// ---------- Router (with navigation generation guard & hub /p/<slug>/ routing) ----------
async function route() {
  const gen = ++state.navGen;
  const main = $("#main");
  main.classList.add("busy");
  clearLivePoll();
  hideTip();
  const key = location.hash.split("?")[0];
  if (key !== lastRouteKey) { window.scrollTo(0, 0); lastRouteKey = key; }
  const rawParts = (location.hash.slice(2).split("?")[0] || (state.hubMode ? "hub" : "runs")).split("/").map(safeDecode);
  let page = rawParts[0], rest = rawParts.slice(1);

  try {
    if (state.hubMode) {
      if (page === "p" && rest[0]) {
        const slug = rest[0];
        page = rest[1] || "runs";
        rest = rest.slice(2);
        if (!(await ensureProjectLoaded(slug, gen))) return;
        if (gen !== state.navGen) return;
      } else {
        state.projectSlug = null;
        loadedProjectSlug = null;
        CFG = { ...HUB_CFG, lang: langPref() || HUB_CFG.lang };
        applyProjectHeader();
        return await pageHub(page === "hub" ? rest[0] : undefined, gen);
      }
    }

    if (page !== "docs") state.currentDoc = null;
    document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === (page === "run" ? "runs" : page)));
    if (page === "experiments") await pageExperiments(gen);
    else if (page === "runs") await pageRuns(rest[0], gen);
    else if (page === "run") await pageRun(rest[0], rest[1] || "overview", gen);
    else if (page === "compare") await pageCompare(rest[0], gen);
    else if (page === "docs") await pageDocs(rest.filter(Boolean).join("/"), gen);
    else if (page === "data") await pageData(rest[0], rest[1], rest[2], gen);
    else await pageRuns(undefined, gen);
  } catch (e) {
    if (gen === state.navGen) {
      setMain(el("div", { class: "empty" }, `${t("error")}: ${e.message}`, el("div", {},
        el("a", { href: state.hubMode && !state.projectSlug ? "#/hub" : routeHref("runs") }, t("backToList")))));
    }
  } finally {
    if (gen === state.navGen) main.classList.remove("busy");
  }
}
addEventListener("hashchange", route);

// ---------- Theme & Sync ----------
$("#theme").onclick = () => {
  const dark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  const next = dark ? "light" : "dark";
  setTheme(next); try { localStorage.setItem("theme", next); } catch {}
  // CSS variables update on their own; only canvas / inline-coloured heatmaps need a redraw.
  if ($(".heat, canvas")) route();
};

$("#lang-btn").onclick = () => {
  CFG.lang = CFG.lang === "ru" ? "en" : "ru";
  try { localStorage.setItem("lang", CFG.lang); } catch {}
  applyProjectHeader();
  route();
};

$("#sync").onclick = async () => {
  const b = $("#sync"); b.disabled = true; b.textContent = `⟳ ${t("syncing")}`;
  const r = await api("/api/sync", { method: "POST" }).catch((e) => ({ ok: false, output: e.message }));
  b.disabled = false; b.textContent = `⟳ ${CFG.sync_label}`;
  showToast(el("div", {}, statusBadge(r.ok ? "ok" : "failed"), " ",
    r.ok ? t("syncOk") : el("pre", { class: "raw", style: "max-height:200px;padding:6px 0" }, r.output)),
    r.ok ? 3000 : 10000);
  route();
};

// ---------- Init ----------
(async () => {
  try { CFG = { ...CFG, ...(await api("/api/config")) }; } catch {}
  state.hubMode = CFG.mode === "hub";
  if (state.hubMode) HUB_CFG = { ...CFG };
  CFG.lang = langPref() || CFG.lang;
  const urlTheme = new URLSearchParams(location.search).get("theme");
  if (urlTheme === "dark" || urlTheme === "light") setTheme(urlTheme);
  applyProjectHeader();
  if (!state.hubMode) {
    document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.dataset.i18n); });
    state.selected = new Set(sget("cmp", []));
  }
  route();
})();
