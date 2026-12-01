"use strict";

// ---------- Data (Preview, Columns, Hygiene Audit, Graph) ----------
const DATA_RE = /\.(csv|tsv|tab|jsonl|ndjson|json|parquet|pq|feather|arrow|ipc|npy|npz|graphml|gexf|gml|edgelist|edges|el|mtx)(\.gz)?$/i;
const fmtBytes = (b) => b < 1024 ? `${b} B` : b < 1 << 20 ? `${(b / 1024).toFixed(1)} KB` : b < 1 << 30 ? `${(b / (1 << 20)).toFixed(1)} MB` : `${(b / (1 << 30)).toFixed(2)} GB`;
const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
const dataHref = (path, tab, member) => routeHref(`data/${encodeURIComponent(path)}/${tab || ""}${member ? "/" + encodeURIComponent(member) : ""}`);

async function sideDatasets(active, gen) {
  const list = await api("/api/datasets");
  if (gen !== state.navGen) return list;
  const q = el("input", { type: "search", placeholder: t("dataFilter"), style: "width:100%;margin:0 0 8px" });
  const box = el("div");
  const render = () => {
    const f = q.value.toLowerCase();
    box.replaceChildren(...list.filter((d) => d.path.toLowerCase().includes(f)).map((d) =>
      el("a", { href: dataHref(d.path), class: d.path === active ? "active" : "", title: d.path },
        el("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, d.path),
        el("span", { class: "count" }, d.kind === "unsafe" ? "⚠" : d.format))));
  };
  q.oninput = render; render();
  setSide(el("h4", {}, t("navData")), q, box);
  return list;
}

async function pageData(path, tab, member, gen) {
  const list = await sideDatasets(path, gen);
  if (gen !== state.navGen) return;
  if (!path) {
    return setMain(el("h1", {}, t("navData")),
      list.length ? el("div", { class: "sub" }, t("dataPick", list.length)) : el("div", { class: "empty" }, t("noDatasets")));
  }
  setMain(el("div", { class: "empty" }, "…"));
  const info = await api(`/api/dataset?${qs({ path, member })}`);
  if (gen !== state.navGen) return;
  const graphable = info.graph || info.kind === "graph";
  const tabs = [...(info.columns ? ["preview", "columns", "audit"] : []), ...(graphable ? ["graph"] : [])];
  tab = tabs.includes(tab) ? tab : (info.kind === "graph" ? "graph" : tabs[0]);
  const memberSel = info.members && info.members.length
    ? el("label", { class: "sub", style: "margin:0" }, `${t("member")}: `, (() => {
        const s = el("select", {}, ...info.members.map((m) => { const o = el("option", { value: m }, m); o.selected = m === (member || info.members[0]); return o; }));
        s.onchange = () => (location.hash = dataHref(path, tab, s.value));
        return s;
      })())
    : null;
  const body = el("div");
  setMain(
    el("div", { class: "sub" }, t("navData")),
    el("h1", { class: "mono", style: "overflow-wrap:anywhere" }, path),
    el("div", { class: "toolbar" }, el("span", { class: "tag" }, info.format), el("span", { class: "tag" }, fmtBytes(info.size)),
      info.total_rows != null ? el("span", { class: "tag" }, t("nRows", info.total_rows, info.total_exact)) : null,
      info.columns ? el("span", { class: "tag" }, t("nCols", info.columns.length)) : null, memberSel),
    tabs.length ? el("div", { class: "tabs" }, ...tabs.map((tb) => el("a", { href: dataHref(path, tb, member), class: tb === tab ? "active" : "" }, t("dtab_" + tb)))) : null,
    body,
  );
  if (info.error) return body.append(el("div", { class: "card pad" }, statusBadge("failed"), " ", info.error));
  if (tab === "preview") return dataPreview(info, path, member, body);
  if (tab === "columns") return dataColumns(info, body);
  if (tab === "audit") return dataAudit(info, path, member, list, body, gen);
  if (tab === "graph") return dataGraph(path, member, body, gen);
}

function dataPreview(info, path, member, body) {
  const limit = 50;
  let offset = 0;
  const box = el("div"), nav = el("div", { class: "toolbar" });
  const types = Object.fromEntries(info.columns.map((c) => [c, info.stats[c]?.type]));
  const draw = (rows) => {
    box.replaceChildren(el("div", { class: "card scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", { class: "num" }, "#"), ...info.columns.map((c) =>
        el("th", { class: ["int", "float"].includes(types[c]) ? "num" : "" }, c, " ", el("span", { class: "tag" }, types[c] || "?"))))),
      el("tbody", {}, ...rows.map((r, i) => el("tr", {}, el("td", { class: "num", style: "color:var(--text-muted)" }, offset + i),
        ...info.columns.map((c, j) => el("td", { class: ["int", "float"].includes(types[c]) ? "num" : "mono" }, fmt(r[j])))))))));
    const total = info.total_rows;
    nav.replaceChildren(
      el("button", { disabled: offset === 0, onclick: () => go(Math.max(0, offset - limit)) }, "←"),
      el("span", { class: "sub", style: "margin:0" }, t("rowsRange", offset, offset + rows.length, total, info.total_exact)),
      el("button", { disabled: rows.length < limit || (total != null && offset + limit >= total), onclick: () => go(offset + limit) }, "→"));
  };
  const go = async (o) => {
    offset = o;
    const r = o === 0 ? { rows: info.preview } : await api(`/api/dataset/rows?${qs({ path, member, offset, limit })}`);
    if (r.error) return box.replaceChildren(el("div", { class: "card pad" }, r.error));
    draw(r.rows);
  };
  body.append(nav, box);
  go(0);
}

function miniHist(counts, lo, hi) {
  const NS = "http://www.w3.org/2000/svg", W = 220, H = 48, n = counts.length, max = Math.max(...counts, 1);
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("width", W); svg.setAttribute("height", H);
  const bw = W / n;
  counts.forEach((c, i) => {
    const h = c ? Math.max(2, (c / max) * (H - 2)) : 0;
    const r = document.createElementNS(NS, "rect");
    Object.entries({ x: i * bw + 1, y: H - h, width: Math.max(1, bw - 2), height: h, rx: 1.5, fill: "var(--series-1)" }).forEach(([k, v]) => r.setAttribute(k, v));
    const a = lo + (hi - lo) * i / n, b = lo + (hi - lo) * (i + 1) / n;
    const hit = document.createElementNS(NS, "rect");
    Object.entries({ x: i * bw, y: 0, width: bw, height: H, fill: "transparent" }).forEach(([k, v]) => hit.setAttribute(k, v));
    hit.addEventListener("pointermove", (e) => showTip(e, [el("div", { class: "v" }, String(c)), el("div", { class: "l" }, `[${fmt(a)}, ${fmt(b)})`)]));
    hit.addEventListener("pointerleave", hideTip);
    svg.append(r, hit);
  });
  return svg;
}

function topBars(top) {
  const max = Math.max(...top.map((x) => x[1]), 1);
  return el("div", {}, ...top.map(([v, c]) => el("div", { style: "display:grid;grid-template-columns:minmax(60px,110px) 1fr 44px;gap:8px;align-items:center;font-size:12px;margin:2px 0" },
    el("span", { class: "mono", style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap", title: String(v) }, fmt(v)),
    el("span", { style: `height:8px;border-radius:0 4px 4px 0;background:var(--series-1);width:${(100 * c / max).toFixed(1)}%` }),
    el("span", { class: "num", style: "color:var(--text-muted);text-align:right" }, String(c)))));
}

function dataColumns(info, body) {
  const n = info.rows_scanned;
  body.append(el("div", { class: "sub" }, t("rowsScanned", n)),
    el("div", { class: "grid2" }, ...info.columns.map((c) => {
      const s = info.stats[c];
      const miss = n ? (100 * s.missing / n).toFixed(1) : "0";
      const kv = [[t("count"), s.count], [t("missing"), `${s.missing} (${miss}%)`], [t("unique"), s.unique_capped ? `≥ ${s.unique}` : s.unique]];
      if (s.mean !== undefined) kv.push([t("min"), fmt(s.min)], [t("mean"), fmt(s.mean)], [t("median"), fmt(s.median)], [t("max"), fmt(s.max)], [t("std"), fmt(s.std)]);
      return el("div", { class: "card pad" },
        el("div", { style: "display:flex;justify-content:space-between;align-items:center;margin-bottom:8px" },
          el("b", { class: "mono" }, c), el("span", { class: "tag" }, s.type)),
        el("dl", { class: "kv", style: "font-size:13px" }, ...kv.flatMap(([k, v]) => [el("dt", {}, k), el("dd", { class: "mono" }, String(v))])),
        s.hist ? el("div", { style: "margin-top:10px" }, miniHist(s.hist.counts, s.hist.lo, s.hist.hi)) : null,
        s.top ? el("div", { style: "margin-top:10px" }, topBars(s.top)) : null);
    })));
}

// ---------- Dataset Hygiene / Audit tab ----------
async function dataAudit(info, path, member, list, body, gen) {
  const mkSel = (opts) => el("select", {}, el("option", { value: "" }, "auto"), ...opts.map((c) => el("option", { value: c }, c)));
  const textSel = mkSel(info.columns);
  const labelSel = mkSel(info.columns);
  const others = list.filter((d) => d.path !== path && d.kind !== "unsafe" && d.kind !== "graph");
  const cmpSel = el("select", {}, el("option", { value: "" }, t("none")), ...others.map((d) => el("option", { value: d.path }, d.path)));
  const out = el("div");

  const run = async () => {
    out.replaceChildren(el("div", { class: "empty" }, t("loading")));
    const r = await api(`/api/dataset/audit?${qs({ path, member, compare: cmpSel.value, text_col: textSel.value, label_col: labelSel.value })}`);
    if (gen !== state.navGen) return;
    if (r.error) return out.replaceChildren(el("div", { class: "card pad" }, statusBadge("failed"), " ", r.error));
    if (!textSel.value && r.text_col) textSel.value = r.text_col;
    if (!labelSel.value && r.label_col) labelSel.value = r.label_col;

    const d = r.duplicates, h = r.hygiene.totals;
    const totalUni = h.bidi + h.invisible + h.replacement + h.special_tokens;
    const tile = (label, value) => el("div", { class: "card pad tile" },
      el("div", { class: "sub", style: "margin:0 0 2px;font-size:12px" }, label),
      el("div", { class: "tile-val" }, value));

    const alertNodes = r.alerts.length
      ? r.alerts.map((a) => el("div", { class: `alert alert-${a.level}` }, a.msg))
      : [el("div", { class: "alert alert-ok" }, `✓ ${t("auditClean")}`)];

    const nodes = [
      el("div", { class: "tiles" },
        tile(t("exactDups"), `${d.exact_rows} (${d.exact_pct}%)`),
        tile(t("textDups"), String(d.text_duplicates)),
        tile(t("labelConflicts"), String(d.label_conflicts)),
        tile(t("unicodeIssues"), String(totalUni))),
      ...alertNodes,
    ];

    if (d.conflict_samples && d.conflict_samples.length) {
      nodes.push(
        el("h2", {}, `${t("conflictsTitle")} (${d.label_conflicts})`),
        el("div", { class: "card scroll" }, el("table", {},
          el("thead", {}, el("tr", {}, el("th", {}, r.text_col), el("th", {}, r.label_col), el("th", { class: "num" }, t("count")))),
          el("tbody", {}, ...d.conflict_samples.map((c) => el("tr", {},
            el("td", { class: "mono", style: "white-space:normal;max-width:460px" }, c.text),
            el("td", { class: "mono" }, Object.entries(c.labels).map(([k, v]) => `${k}: ${v}`).join(", ")),
            el("td", { class: "num" }, String(c.count))))))),
      );
    }

    const byCol = Object.entries(r.hygiene.by_column || {});
    if (byCol.length) {
      nodes.push(
        el("h2", {}, t("hygieneTitle")),
        el("div", { class: "card scroll", style: "margin-bottom:12px" }, el("table", {},
          el("thead", {}, el("tr", {}, el("th", {}, "Column"), el("th", { class: "num" }, "Bidi"), el("th", { class: "num" }, "Invisible/Ctrl"),
            el("th", { class: "num" }, "U+FFFD"), el("th", { class: "num" }, "Special tokens"), el("th", { class: "num" }, "Whitespace"))),
          el("tbody", {}, ...byCol.map(([col, c]) => el("tr", {},
            el("td", { class: "mono" }, col),
            el("td", { class: "num" }, String(c.bidi)), el("td", { class: "num" }, String(c.invisible)),
            el("td", { class: "num" }, String(c.replacement)), el("td", { class: "num" }, String(c.special_tokens)),
            el("td", { class: "num" }, String(c.whitespace))))))),
      );
    }
    if (r.hygiene.samples && r.hygiene.samples.length) {
      nodes.push(el("div", { class: "card scroll" }, el("table", {},
        el("thead", {}, el("tr", {}, el("th", { class: "num" }, "Row"), el("th", {}, "Column"), el("th", {}, "Flags"), el("th", {}, "Snippet"))),
        el("tbody", {}, ...r.hygiene.samples.map((s) => el("tr", {},
          el("td", { class: "num" }, String(s.row)),
          el("td", { class: "mono" }, s.column),
          el("td", {}, ...s.flags.map((f) => el("span", { class: "tag" }, f))),
          el("td", { class: "mono", style: "white-space:normal;max-width:460px" }, s.snippet)))))));
    }

    if (r.compare) {
      const cmpD = r.compare;
      nodes.push(
        el("h2", {}, `${t("compareTitle")}: ${r.compare_path}`),
        el("div", { class: "card pad", style: "margin-bottom:12px" },
          el("dl", { class: "kv" },
            el("dt", {}, "Rows (B)"), el("dd", { class: "mono" }, String(cmpD.rows_b)),
            el("dt", {}, "Exact row overlap"), el("dd", { class: "mono" }, cmpD.exact_row_overlap == null ? "—" : String(cmpD.exact_row_overlap)),
            ...(cmpD.text_overlap ? [
              el("dt", {}, t("textOverlap")),
              el("dd", { class: "mono" }, `${cmpD.text_overlap.count} (${cmpD.text_overlap.pct_of_b}% of B)`),
            ] : []),
            ...(cmpD.only_a.length ? [el("dt", {}, "Only in A"), el("dd", { class: "mono" }, cmpD.only_a.join(", "))] : []),
            ...(cmpD.only_b.length ? [el("dt", {}, "Only in B"), el("dd", { class: "mono" }, cmpD.only_b.join(", "))] : []))),
        el("div", { class: "card scroll" }, el("table", {},
          el("thead", {}, el("tr", {}, el("th", {}, "Column"), el("th", {}, "Type"), el("th", { class: "num" }, "TVD"), el("th", {}, "Shift details"), el("th", { class: "num" }, "Miss A → B"))),
          el("tbody", {}, ...Object.entries(cmpD.columns || {}).map(([col, c]) => {
            const detail = c.kind === "numeric"
              ? `mean ${fmt(c.mean_a)} → ${fmt(c.mean_b)} (Δ ${fmt(c.mean_diff)}), OOR ${c.out_of_range_pct}%`
              : `unseen in A: ${c.unseen_in_a}${c.unseen_samples?.length ? ` (${c.unseen_samples.slice(0, 4).join(", ")})` : ""}`;
            return el("tr", {},
              el("td", { class: "mono" }, col),
              el("td", {}, el("span", { class: "tag" }, c.kind)),
              el("td", { class: "num mono", style: c.tvd >= 0.25 ? "color:var(--critical);font-weight:600" : "" }, c.tvd.toFixed(3)),
              el("td", { class: "mono", style: "white-space:normal" }, detail),
              el("td", { class: "num mono" }, `${c.missing_pct_a}% → ${c.missing_pct_b}%`));
          })))),
      );
    }

    out.replaceChildren(...nodes);
  };

  body.append(
    el("div", { class: "card pad", style: "margin-bottom:12px" },
      el("div", { class: "controls", style: "margin:0" },
        el("label", {}, t("textCol"), textSel),
        el("label", {}, t("labelCol"), labelSel),
        el("label", {}, t("compareWith"), cmpSel),
        el("button", { class: "primary", onclick: run }, t("runAudit")))),
    out,
  );
  run();
}

// ---------- Graph viewer ----------
function forceLayout(n, edges, W, H) {
  let seed = 12345;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
  const P = Array.from({ length: n }, (_, i) => {
    const a = 2 * Math.PI * i / Math.max(n, 1), r = Math.min(W, H) * (0.15 + 0.25 * rnd());
    return [W / 2 + Math.cos(a) * r, H / 2 + Math.sin(a) * r];
  });
  if (n <= 1) return n ? [[W / 2, H / 2]] : P;
  const k = 0.75 * Math.sqrt((W * H) / n), iters = n > 500 ? 90 : n > 250 ? 160 : 260;
  let temp = W / 8;
  for (let it = 0; it < iters; it++) {
    const D = Array.from({ length: n }, () => [0, 0]);
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      let dx = P[i][0] - P[j][0], dy = P[i][1] - P[j][1];
      const d2 = Math.max(dx * dx + dy * dy, 0.01), f = (k * k) / d2;
      dx *= f; dy *= f; D[i][0] += dx; D[i][1] += dy; D[j][0] -= dx; D[j][1] -= dy;
    }
    for (const [a, b] of edges) {
      if (a === b) continue;
      const dx = P[a][0] - P[b][0], dy = P[a][1] - P[b][1], d = Math.max(Math.hypot(dx, dy), 0.01), f = d / k;
      D[a][0] -= dx * f; D[a][1] -= dy * f; D[b][0] += dx * f; D[b][1] += dy * f;
    }
    for (let i = 0; i < n; i++) {
      D[i][0] += (W / 2 - P[i][0]) * 0.05; D[i][1] += (H / 2 - P[i][1]) * 0.05;
      const d = Math.max(Math.hypot(D[i][0], D[i][1]), 0.01), m = Math.min(d, temp);
      P[i][0] = Math.min(W - 12, Math.max(12, P[i][0] + D[i][0] / d * m));
      P[i][1] = Math.min(H - 12, Math.max(12, P[i][1] + D[i][1] / d * m));
    }
    temp *= 0.97;
  }
  return P;
}

async function dataGraph(path, member, body, gen) {
  const st = sget(`graph:${path}`, {}), u = new URLSearchParams(location.search);
  const ctl = {
    node: u.get("node") || "", hops: +u.get("hops") || 2, max: +u.get("max_nodes") || 200,
    color: u.get("color") ?? st.color ?? "", nodes: u.get("nodes") ?? st.nodes ?? "", nodeId: u.get("node_id") ?? st.nodeId ?? "",
  };
  const summaryBox = el("div"), histBox = el("div"), viewBox = el("div");
  const nodeIn = el("input", { type: "text", placeholder: t("centerAuto"), style: "width:160px" });
  nodeIn.value = ctl.node;
  const hopsSel = el("select", {}, ...[1, 2, 3].map((h) => { const o = el("option", { value: h }, h); o.selected = h === ctl.hops; return o; }));
  const maxSel = el("select", {}, ...[50, 100, 200, 400].map((h) => { const o = el("option", { value: h }, h); o.selected = h === ctl.max; return o; }));
  const colorSel = el("select");
  const dir = path.includes("/") ? path.slice(0, path.lastIndexOf("/") + 1) : "";
  const siblings = (await api("/api/datasets")).filter((d) => d.path !== path && d.path.startsWith(dir) && !d.path.slice(dir.length).includes("/") && d.kind !== "unsafe" && d.kind !== "graph");
  if (gen !== state.navGen) return;
  const nodesSel = el("select", {}, el("option", { value: "" }, t("none")), ...siblings.map((d) => { const o = el("option", { value: d.path }, d.path.slice(dir.length)); o.selected = d.path === ctl.nodes; return o; }));
  const idSel = el("select");
  const fillIds = async () => {
    idSel.replaceChildren();
    if (!nodesSel.value) return;
    const r = await api(`/api/dataset/columns?${qs({ path: nodesSel.value })}`).catch(() => ({ columns: [] }));
    const cols = r.columns || [];
    const guess = cols.includes(ctl.nodeId) ? ctl.nodeId : cols.find((c) => /(^|_)id$/i.test(c)) || cols[0];
    idSel.append(...cols.map((c) => { const o = el("option", { value: c }, c); o.selected = c === guess; return o; }));
  };
  nodesSel.onchange = async () => { await fillIds(); load(); };
  idSel.onchange = () => load();
  await fillIds();
  if (gen !== state.navGen) return;
  const save = () => sset(`graph:${path}`, { color: ctl.color, nodes: nodesSel.value, nodeId: idSel.value });

  body.append(summaryBox, histBox,
    el("div", { class: "card pad" }, el("div", { class: "controls" },
      el("label", {}, t("centerNode"), nodeIn), el("label", {}, t("hops"), hopsSel), el("label", {}, t("maxNodes"), maxSel),
      el("label", {}, t("colorBy"), colorSel), el("label", {}, t("nodeAttrsFrom"), nodesSel), el("label", {}, t("idColumn"), idSel),
      el("button", { class: "primary", onclick: () => load() }, t("apply"))), viewBox));
  nodeIn.onkeydown = (e) => { if (e.key === "Enter") load(); };
  hopsSel.onchange = maxSel.onchange = () => load();

  let data = null;
  async function load(center) {
    if (center !== undefined) nodeIn.value = center;
    viewBox.replaceChildren(el("div", { class: "empty" }, t("loading")));
    data = await api(`/api/graph?${qs({ path, member, node: nodeIn.value.trim(), hops: hopsSel.value, max_nodes: maxSel.value, nodes: nodesSel.value, node_id: nodesSel.value ? idSel.value : "" })}`);
    if (gen !== state.navGen) return;
    save();
    if (data.error) { summaryBox.replaceChildren(); return viewBox.replaceChildren(el("div", { class: "empty" }, data.error)); }
    drawSummary(data.summary); drawHist(data.summary.degree_hist);
    const attrs = ["", "hop", ...data.summary.attributes];
    if (!attrs.includes(ctl.color)) ctl.color = "";
    colorSel.replaceChildren(...attrs.map((a) => { const o = el("option", { value: a }, a || t("none")); o.selected = a === ctl.color; return o; }));
    colorSel.onchange = () => { ctl.color = colorSel.value; save(); draw(); };
    draw();
  }

  function drawSummary(s) {
    const tile = (label, value) => el("div", { class: "card pad tile" },
      el("div", { class: "sub", style: "margin:0 0 2px;font-size:12px" }, label), el("div", { class: "tile-val" }, value));
    const num = (x) => typeof x === "number" ? x.toLocaleString() : x;
    summaryBox.replaceChildren(
      el("div", { class: "tiles" },
        tile(t("nodes"), num(s.nodes)), tile(t("edges"), num(s.edges)), tile(t("components"), num(s.components)),
        tile(t("largestComponent"), `${num(s.largest_component)} (${(100 * s.largest_component / Math.max(s.nodes, 1)).toFixed(1)}%)`),
        tile(t("meanDeg"), s.degree.mean.toFixed(2)), tile(t("maxDeg"), num(s.degree.max))),
      el("div", { class: "card pad", style: "margin-bottom:12px" }, el("dl", { class: "kv" }, ...[
        [t("graphType"), s.directed ? t("directed") : t("undirected")], [t("density"), s.density.toExponential(2)],
        [t("medianDeg"), fmt(s.degree.median)], [t("isolated"), num(s.isolated)], [t("selfLoops"), num(s.self_loops)],
        ...(s.duplicate_edges !== undefined ? [[t("duplicates"), num(s.duplicate_edges)]] : []),
        ...(s.reciprocity !== undefined ? [[t("reciprocity"), s.reciprocity.toFixed(3)]] : []),
        [t("source"), s.note + (data.node_attrs_from ? ` · ${t("nodeAttrsFrom").toLowerCase()} ${data.node_attrs_from}` : "")],
      ].flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])),
        s.truncated ? el("div", { class: "sub", style: "margin:8px 0 0" }, "⚠ ", t("graphTruncated")) : null));
  }

  function drawHist(bins) {
    const NS = "http://www.w3.org/2000/svg", W = 760, H = 170, L = 48, B = 34, T = 8, n = bins.length;
    const max = Math.max(...bins.map((b) => b.count), 1), bw = (W - L - 8) / Math.max(n, 1);
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("role", "img"); svg.setAttribute("aria-label", t("degreeDist"));
    const s = (tag, a) => { const e = document.createElementNS(NS, tag); Object.entries(a).forEach(([k, v]) => e.setAttribute(k, v)); return e; };
    for (let i = 0; i <= 3; i++) {
      const y = T + (H - T - B) * i / 3;
      svg.append(s("line", { x1: L, x2: W - 8, y1: y, y2: y, stroke: "var(--border)" }));
      const tx = s("text", { x: L - 6, y: y + 4, "text-anchor": "end", fill: "var(--text-muted)", "font-size": 11 }); tx.textContent = Math.round(max * (1 - i / 3)).toLocaleString(); svg.append(tx);
    }
    bins.forEach((b, i) => {
      const h = b.count ? Math.max(2, (b.count / max) * (H - T - B)) : 0, x = L + i * bw;
      svg.append(s("rect", { x: x + 1, y: H - B - h, width: Math.max(1, bw - 2), height: h, rx: 3, fill: "var(--series-1)" }));
      const label = b.lo === b.hi ? String(b.lo) : `${b.lo}–${b.hi}`;
      const tx = s("text", { x: x + bw / 2, y: H - B + 14, "text-anchor": "middle", fill: "var(--text-muted)", "font-size": 10 }); tx.textContent = label; svg.append(tx);
      const hit = s("rect", { x, y: T, width: bw, height: H - T - B, fill: "transparent" });
      hit.addEventListener("pointermove", (e) => showTip(e, [el("div", { class: "v" }, b.count.toLocaleString()), el("div", { class: "l" }, `${t("degree")} ${label}`)]));
      hit.addEventListener("pointerleave", hideTip);
      svg.append(hit);
    });
    const xl = s("text", { x: L + (W - L) / 2, y: H - 4, "text-anchor": "middle", fill: "var(--text-muted)", "font-size": 11 }); xl.textContent = t("degreeAxis"); svg.append(xl);
    histBox.replaceChildren(el("h2", {}, t("degreeDist")), el("div", { class: "card pad chart", style: "margin-bottom:12px" }, svg));
  }

  function draw() {
    const smp = data.sample, nodes = smp.nodes, css = getComputedStyle(document.documentElement);
    const cvar = (v) => css.getPropertyValue(v).trim();
    let colorOf = () => cvar("--series-1"), legend = [];
    if (ctl.color) {
      const vals = nodes.map((nd) => ctl.color === "hop" ? nd.hop : nd.attrs[ctl.color]);
      const distinct = [...new Set(vals.filter((v) => v !== null && v !== undefined).map(String))];
      const numeric = vals.every((v) => v === null || v === undefined || typeof v === "number");
      if (numeric && distinct.length > 8) {
        const xs = vals.filter((v) => typeof v === "number"), lo = Math.min(...xs), hi = Math.max(...xs);
        colorOf = (i) => typeof vals[i] === "number" ? rampColor(hi > lo ? (vals[i] - lo) / (hi - lo) : 0.5).bg : cvar("--text-muted");
        legend = [[rampColor(0).bg, fmt(lo)], [rampColor(1).bg, fmt(hi)]];
      } else {
        const counts = {}; vals.forEach((v) => { const k = String(v); counts[k] = (counts[k] || 0) + 1; });
        const cats = distinct.sort((a, b) => counts[b] - counts[a] || cmp(a, b)).slice(0, 7);
        const slot = Object.fromEntries(cats.map((c, i) => [c, cvar(`--series-${i + 1}`)]));
        colorOf = (i) => slot[String(vals[i])] || cvar("--text-muted");
        legend = cats.map((c) => [slot[c], `${c} (${counts[c]})`]);
        if (distinct.length > cats.length) legend.push([cvar("--text-muted"), t("other")]);
      }
    }
    const wrap = el("div", { style: "position:relative" });
    const canvas = el("canvas", { style: "width:100%;height:560px;display:block;border-radius:8px;background:var(--surface-2);cursor:pointer" });
    wrap.append(canvas);
    viewBox.replaceChildren(...keep([
      el("div", { class: "sub", style: "margin:10px 0 8px" }, t("egoTitle", smp.center, nodes.length, smp.edges.length), smp.truncated ? ` · ${t("truncatedSample")}` : "", ` · ${t("clickHint")}`),
      wrap,
      legend.length ? el("div", { class: "legend" }, ...legend.map(([c, l]) => el("span", {}, el("i", { style: `background:${c};height:10px;width:10px;border-radius:50%` }), l))) : null,
    ]));
    const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = 560;
    canvas.width = W * dpr; canvas.height = H * dpr;
    const ctx = canvas.getContext("2d"); ctx.scale(dpr, dpr);
    const P = forceLayout(nodes.length, smp.edges, W, H);
    const radius = nodes.map((nd) => Math.min(14, 3 + 1.6 * Math.log2(1 + nd.deg)));
    const byDeg = nodes.map((_, i) => i).sort((a, b) => nodes[b].deg - nodes[a].deg).slice(0, 8);
    const render = (hover) => {
      ctx.clearRect(0, 0, W, H);
      ctx.strokeStyle = cvar("--text-muted"); ctx.globalAlpha = smp.edges.length > 800 ? 0.18 : 0.35; ctx.lineWidth = 1;
      const arrows = smp.directed && smp.edges.length <= 600;
      for (const [a, b] of smp.edges) {
        ctx.beginPath(); ctx.moveTo(P[a][0], P[a][1]); ctx.lineTo(P[b][0], P[b][1]); ctx.stroke();
        if (arrows && a !== b) {
          const ang = Math.atan2(P[b][1] - P[a][1], P[b][0] - P[a][0]), x = P[b][0] - Math.cos(ang) * (radius[b] + 2), y = P[b][1] - Math.sin(ang) * (radius[b] + 2);
          ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x - 7 * Math.cos(ang - 0.4), y - 7 * Math.sin(ang - 0.4)); ctx.lineTo(x - 7 * Math.cos(ang + 0.4), y - 7 * Math.sin(ang + 0.4)); ctx.closePath();
          ctx.fillStyle = cvar("--text-muted"); ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
      nodes.forEach((nd, i) => {
        ctx.beginPath(); ctx.arc(P[i][0], P[i][1], radius[i], 0, 2 * Math.PI);
        ctx.fillStyle = colorOf(i); ctx.fill();
        ctx.lineWidth = i === 0 || i === hover ? 2.5 : 1.5;
        ctx.strokeStyle = i === 0 || i === hover ? cvar("--text-primary") : cvar("--surface-2"); ctx.stroke();
      });
      ctx.fillStyle = cvar("--text-primary"); ctx.font = "11px system-ui, sans-serif";
      new Set([0, ...byDeg, ...(hover != null ? [hover] : [])]).forEach((i) => {
        const w = ctx.measureText(nodes[i].id).width, right = P[i][0] + radius[i] + 3 + w <= W - 4;
        ctx.fillText(nodes[i].id, right ? P[i][0] + radius[i] + 3 : P[i][0] - radius[i] - 3 - w, Math.max(12, P[i][1] - radius[i] - 2));
      });
    };
    render();
    const nearest = (e) => {
      const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
      let best = null, bd = Infinity;
      P.forEach(([px, py], i) => { const d = Math.hypot(px - x, py - y); if (d < radius[i] + 8 && d < bd) { bd = d; best = i; } });
      return best;
    };
    canvas.onpointermove = (e) => {
      const i = nearest(e);
      render(i);
      if (i == null) return hideTip();
      const nd = nodes[i];
      showTip(e, [el("div", { class: "v" }, nd.id),
        el("div", { class: "l" }, smp.directed ? `${t("degree")} ${nd.deg} (in ${nd.in}, out ${nd.out})` : `${t("degree")} ${nd.deg}`),
        el("div", { class: "l" }, `hop ${nd.hop}`),
        ...Object.entries(nd.attrs).slice(0, 10).map(([k, v]) => el("div", { class: "l" }, `${k}: ${fmt(v)}`))]);
    };
    canvas.onpointerleave = () => { render(); hideTip(); };
    canvas.onclick = (e) => { const i = nearest(e); if (i != null && i !== 0) { hideTip(); load(nodes[i].id); } };
  }

  load();
}
