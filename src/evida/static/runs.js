"use strict";

// Local wrappers: core.js helpers may not be merged yet (names differ to avoid redeclaration clashes).
const rbCopy = async (str) => {
  try {
    if (typeof copyText === "function") await copyText(str);
    else await navigator.clipboard.writeText(str);
    showToast(t("copied"));
  } catch (e) { showToast(e.message || String(e)); }
};
const rbLower = (m) => (typeof isLowerBetter === "function" ? isLowerBetter(m) : /loss|err|mse|mae|rmse|perplex|wer|cer/i.test(m || ""));
const rbSize = (b) => (typeof b !== "number" ? "" : b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1048576).toFixed(1)} MB`);
const rbDate = (s) => (s || "").replace("T", " ").slice(0, 16);
const rbRunLink = (id) => el("a", { href: routeHref(`run/${encodeURIComponent(id)}`), class: "mono" }, id);

function sideExperiments(active) {
  const info = {};
  for (const r of state.runs) {
    const o = (info[r.experiment] ||= { n: 0, ok: 0, failed: 0, running: 0, nov: 0 });
    o.n++;
    if (r.status === "ok") o.ok++; else if (r.status === "failed") o.failed++; else if (r.status === "running") o.running++;
    if (!r.verdict) o.nov++;
  }
  const list = el("div");
  const link = (name, label, n, o) => el("a", {
    href: name ? routeHref(`runs/${encodeURIComponent(name)}`) : routeHref("runs"),
    class: active === name ? "active" : "",
    title: o ? `${label}: ${t("st_ok")} ${o.ok} · ${t("st_failed")} ${o.failed} · ${t("st_running")} ${o.running} · ${t("noVerdict")} ${o.nov}` : label,
  }, el("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, label),
  o && (o.failed || o.running) ? el("span", { class: "side-dot", style: `background:var(${o.failed ? "--critical" : "--warning"})` }) : null,
  el("span", { class: "count" }, n));
  const renderList = () => {
    const f = (state.sideFilter || "").trim().toLowerCase();
    list.replaceChildren(
      link(undefined, t("allRuns"), state.runs.length),
      ...Object.keys(info).sort(cmp).filter((k) => !f || k.toLowerCase().includes(f)).map((k) => link(k, k, info[k].n, info[k])));
  };
  const inp = el("input", { type: "search", class: "side-filter", placeholder: t("filterSidebar"), value: state.sideFilter || "" });
  inp.oninput = () => { state.sideFilter = inp.value; renderList(); }; // only the list is rebuilt, so the input keeps focus
  renderList();
  setSide(
    el("h4", {}, t("experiments")),
    inp,
    el("a", { href: routeHref("experiments"), class: active === "__registry__" ? "active" : "" }, t("expRegistry")),
    list,
  );
  list.querySelector("a.active")?.scrollIntoView({ block: "nearest" });
}

// ---------- Experiments & prereg registry ----------
async function pageExperiments(gen) {
  const [, prereg] = await Promise.all([loadRuns(), api("/api/prereg").catch(() => [])]);
  if (gen !== state.navGen) return;
  sideExperiments("__registry__");
  const metric = pickSummaryCols(state.runs)[0];
  const lower = rbLower(metric);
  const groups = new Map();
  for (const r of state.runs) {
    if (!groups.has(r.experiment)) groups.set(r.experiment, { name: r.experiment, runs: [], st: {}, vd: {}, pre: 0, preKnown: false, last: null, best: null });
    const g = groups.get(r.experiment);
    g.runs.push(r);
    g.st[r.status] = (g.st[r.status] || 0) + 1;
    if (r.verdict) g.vd[r.verdict] = (g.vd[r.verdict] || 0) + 1;
    if (r.has_prereg !== undefined) g.preKnown = true;
    if (r.has_prereg) g.pre++;
    if (!g.last || (r.started_at || "") > (g.last.started_at || "")) g.last = r;
    const v = metric ? flatten(r.summary || {})[metric] : null;
    if (Number.isFinite(v) && (!g.best || (lower ? v < g.best.v : v > g.best.v))) g.best = { v, run: r };
  }
  const rows = [...groups.values()];
  const q = el("input", { type: "search", placeholder: t("filterRuns"), style: "width:220px" });
  let sortKey = "last", sortAsc = false;
  const cols = [
    { key: "name", label: t("colExperiment"), val: (g) => g.name },
    { key: "n", label: t("colRuns"), num: true, val: (g) => g.runs.length },
    { key: "st", label: t("colStatus"), val: (g) => (g.st.failed || 0) * 1e6 + (g.st.running || 0) * 1e3 + (g.st.incomplete || 0) },
    { key: "vd", label: t("colVerdict"), num: true, val: (g) => Object.values(g.vd).reduce((a, b) => a + b, 0) },
    { key: "best", label: `${t("colBest")}${metric ? ` (${metric})` : ""}`, num: true, val: (g) => g.best?.v ?? null },
    { key: "pre", label: t("prereg"), num: true, val: (g) => (g.preKnown ? g.pre : null) },
    { key: "last", label: t("colLast"), val: (g) => g.last?.started_at || null },
  ];
  const thead = el("thead"), tbody = el("tbody");
  const renderHead = () => thead.replaceChildren(el("tr", {}, ...cols.map((c) => el("th", {
    class: "sortable" + (c.num ? " num" : ""),
    "aria-sort": sortKey === c.key ? (sortAsc ? "ascending" : "descending") : "none",
    onclick: () => { if (sortKey === c.key) sortAsc = !sortAsc; else { sortKey = c.key; sortAsc = c.key === "name"; } renderHead(); renderBody(); },
  }, c.label + (sortKey === c.key ? (sortAsc ? " ▲" : " ▼") : "")))));
  const renderBody = () => {
    const f = q.value.trim().toLowerCase();
    const col = cols.find((c) => c.key === sortKey);
    const list = rows.filter((g) => !f || g.name.toLowerCase().includes(f)).sort((a, b) => {
      const va = col.val(a), vb = col.val(b);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return cmp(va, vb) * (sortAsc ? 1 : -1);
    });
    if (!list.length) return tbody.replaceChildren(el("tr", {}, el("td", { colspan: cols.length, class: "empty" }, t("noMatch"))));
    tbody.replaceChildren(...list.map((g) => el("tr", {},
      el("td", {}, el("a", { href: routeHref(`runs/${encodeURIComponent(g.name)}`) }, g.name)),
      el("td", { class: "num" }, g.runs.length),
      el("td", {}, ...["ok", "running", "failed", "incomplete"].filter((s) => g.st[s]).map((s) => el("span", { class: "tag", style: "margin-right:4px" }, `${t("st_" + s)} ${g.st[s]}`))),
      el("td", {}, ...Object.entries(g.vd).map(([v, n]) => el("span", { style: "margin-right:4px" }, verdictBadge(v), n > 1 ? ` ×${n}` : ""))),
      el("td", { class: "num mono" }, g.best ? [fmt(g.best.v), " ", el("a", { href: routeHref(`run/${encodeURIComponent(g.best.run.run_id)}`), title: g.best.run.run_id }, "↗")] : "—"),
      el("td", { class: "num" }, g.preKnown ? `${g.pre}/${g.runs.length}` : "—"),
      el("td", {}, g.last ? [rbDate(g.last.started_at) + " ", el("a", { href: routeHref(`run/${encodeURIComponent(g.last.run_id)}`), title: g.last.run_id }, "↗")] : "—"))));
  };
  q.oninput = renderBody;
  renderHead(); renderBody();

  const runTag = (r) => el("span", { style: "display:inline-flex;gap:4px;align-items:center;margin:0 8px 4px 0" },
    rbRunLink(r.run_id), statusBadge(r.status), verdictBadge(r.verdict));
  const missId = (m) => (typeof m === "string" ? m : m.run_id);
  const preTable = prereg.length
    ? el("div", { class: "card table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, t("colFile")), el("th", {}, t("citedRuns")), el("th", {}, t("missingRuns")), el("th", {}))),
      el("tbody", {}, ...prereg.map((p) => el("tr", {},
        el("td", { class: "wrap" }, p.doc_name
          ? el("a", { href: routeHref(`docs/${p.doc_name}`) }, p.title || p.file)
          : el("span", { class: "mono" }, p.title || p.file), p.title ? el("div", { class: "mono sub", style: "margin:0" }, p.file) : null),
        el("td", { class: "wrap" }, ...(p.cited_runs || []).map(runTag)),
        el("td", { class: "wrap" }, ...(p.missing_runs || []).map((m) => el("span", { class: "tag mono", style: "color:var(--critical);margin-right:4px" }, missId(m)))),
        el("td", { class: "num" }, p.doc_name ? el("a", { class: "btn btn-sm", href: apiUrl(`/api/docs/download?${qs({ name: p.doc_name })}`), download: "" }, `↓ .md`) : null))))))
    : el("div", { class: "empty" }, t("noPreregFiles"));
  const uncited = state.runs.filter((r) => r.has_prereg === false);
  const hasExpDocs = prereg.some((p) => p.doc_name && p.doc_name.startsWith("experiments/"));
  const dlGroup = hasExpDocs ? "experiments" : "";
  setMain(
    el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:8px" },
      el("h1", { style: "margin:0" }, t("expRegistry")),
      CFG.has_docs ? el("div", { class: "toolbar", style: "margin:0" },
        el("a", { class: "btn", href: routeHref(dlGroup ? `docs/__all__/${dlGroup}` : "docs/__all__") },
          `${dlGroup ? t("allExpDocs") : t("allProjectDocs")}${prereg.length ? ` (${prereg.length})` : ""}`),
        el("a", { class: "btn primary", href: apiUrl(`/api/docs/download${dlGroup ? `?${qs({ group: dlGroup })}` : ""}`), download: "" },
          `↓ ${t("downloadAllMd")}`)) : null),
    el("div", { class: "toolbar" }, q),
    el("div", { class: "card table-wrap" }, el("table", {}, thead, tbody)),
    el("h2", {}, t("preregRegistry")),
    preTable,
    uncited.length
      ? el("details", { class: "card pad card-details", style: "margin-top:14px" },
        el("summary", {}, `${t("uncitedRuns")} (${uncited.length})`),
        el("div", { style: "margin-top:8px" }, ...uncited.map(runTag)))
      : null,
  );
}

function pickSummaryCols(runs) {
  if (CFG.summary_cols && CFG.summary_cols.length) return CFG.summary_cols;
  const counts = {};
  for (const r of runs) {
    for (const [k, v] of Object.entries(flatten(r.summary || {}))) {
      if (typeof v === "number") counts[k] = (counts[k] || 0) + 1;
    }
  }
  return Object.entries(counts)
    .sort((a, b) => b[1] - a[1] || cmp(a[0], b[0]))
    .slice(0, 4)
    .map(([k]) => k);
}

// ---------- Runs page ----------
async function pageRuns(exp, gen) {
  await loadRuns();
  if (gen !== state.navGen) return;
  const known = new Set(state.runs.map((r) => r.run_id));
  for (const id of [...state.selected]) if (!known.has(id)) state.selected.delete(id); // drop stale selections
  saveSel();
  sideExperiments(exp);
  const baseRuns = state.runs.filter((r) => !exp || r.experiment === exp);
  const metricCols = pickSummaryCols(baseRuns);
  const flatById = new Map(baseRuns.map((r) => [r.run_id, flatten(r.summary || {})]));

  const vkey = skey("runsview:" + (exp || "__all__"));
  let view = {};
  try { view = JSON.parse(sessionStorage.getItem(vkey)) || {}; } catch {}

  const q = el("input", { type: "search", placeholder: t("filterRuns"), style: "width:220px" });
  const statusSel = el("select", {},
    el("option", { value: "" }, t("allStatuses")),
    ...["ok", "running", "failed", "partial", "incomplete"].map((s) => el("option", { value: s }, t("st_" + s))));
  const verdictSel = el("select", {},
    el("option", { value: "" }, t("allVerdicts")),
    ...["accepted", "shipped", "rejected", "closed"].map((v) => el("option", { value: v }, t("vd_" + v))),
    el("option", { value: "none" }, t("noVerdict")));
  q.value = view.q || ""; statusSel.value = view.st || ""; verdictSel.value = view.vd || "";
  const cmpBtn = el("button", {
    class: "primary",
    onclick: () => (location.hash = state.selected.size <= 20 ? routeHref(`compare/${[...state.selected].join(",")}`) : routeHref("compare")),
  });
  const clearBtn = el("button", { onclick: () => { state.selected.clear(); saveSel(); updateBtn(); renderBody(); } });
  const hint = el("span", { class: "sub", style: "margin:0" });
  const allCb = el("input", { type: "checkbox", "aria-label": "select all filtered" });
  const thead = el("thead");
  const tbody = el("tbody");
  let sortKey = view.sortKey || "started_at", sortAsc = view.sortAsc ?? false;
  let limit = 200, shownRuns = [];

  const saveView = () => {
    state.runsView = { q: q.value, st: statusSel.value, vd: verdictSel.value, sortKey, sortAsc };
    try { sessionStorage.setItem(vkey, JSON.stringify(state.runsView)); } catch {}
  };
  const updateBtn = () => {
    const n = state.selected.size;
    cmpBtn.textContent = t("compareN", n); cmpBtn.disabled = n < 2;
    clearBtn.textContent = t("clearSel", n); clearBtn.style.display = n ? "" : "none";
    const inView = baseRuns.filter((r) => state.selected.has(r.run_id)).length;
    hint.textContent = inView < n ? t("selectedInView", n, inView) : "";
    const k = shownRuns.filter((r) => state.selected.has(r.run_id)).length;
    allCb.checked = shownRuns.length > 0 && k === shownRuns.length;
    allCb.indeterminate = k > 0 && k < shownRuns.length;
  };
  allCb.onchange = () => {
    for (const r of shownRuns) allCb.checked ? state.selected.add(r.run_id) : state.selected.delete(r.run_id);
    saveSel(); updateBtn(); renderBody();
  };

  const getVal = (r, key) => {
    if (key.startsWith("m:")) return flatById.get(r.run_id)?.[key.slice(2)] ?? null;
    return r[key] ?? null;
  };

  const cols = [
    { key: null, label: "", sel: true },
    { key: "run_id", label: t("colRun") },
    { key: "experiment", label: t("colExperiment") },
    { key: null, label: t("colTags") },
    { key: "status", label: t("colStatus") },
    { key: "verdict", label: t("colVerdict") },
    ...metricCols.map((m) => ({ key: `m:${m}`, label: m, num: true })),
    { key: "note", label: t("colNote") },
    { key: null, label: "Git" },
    { key: "started_at", label: t("colStarted") },
    { key: "elapsed_s", label: t("colDuration"), num: true },
  ];
  if (!cols.some((c) => c.key === sortKey)) { sortKey = "started_at"; sortAsc = false; }

  const refilter = () => { limit = 200; saveView(); renderBody(); };
  const renderHead = () => {
    thead.replaceChildren(el("tr", {}, ...cols.map((c) => {
      if (c.sel) return el("th", {}, allCb);
      if (!c.key) return el("th", { class: c.num ? "num" : "" }, c.label);
      const arrow = sortKey === c.key ? (sortAsc ? " ▲" : " ▼") : "";
      return el("th", {
        class: "sortable" + (c.num ? " num" : ""),
        "aria-sort": sortKey === c.key ? (sortAsc ? "ascending" : "descending") : "none",
        onclick: () => {
          if (sortKey === c.key) sortAsc = !sortAsc;
          else { sortKey = c.key; sortAsc = !c.num && c.key !== "started_at"; }
          saveView(); renderHead(); renderBody();
        },
      }, c.label + arrow);
    })));
  };

  const setQuery = (v) => { q.value = v; refilter(); };

  const renderBody = () => {
    const f = q.value.trim().toLowerCase();
    const stFilter = statusSel.value;
    const vdFilter = verdictSel.value;
    const filtered = baseRuns.filter((r) => {
      if (stFilter && r.status !== stFilter) return false;
      if (vdFilter === "none" && r.verdict) return false;
      if (vdFilter && vdFilter !== "none" && r.verdict !== vdFilter) return false;
      if (!f) return true;
      const hay = [
        r.run_id, r.experiment, r.status, r.verdict, r.note, r.git_commit,
        ...Object.entries(r.tags || {}).flatMap(([k, v]) => [`${k}=${v}`, `${k}:${v}`, String(v)]),
      ].filter(Boolean).join(" ").toLowerCase();
      return hay.includes(f);
    });
    const sorted = [...filtered].sort((a, b) => {
      const va = getVal(a, sortKey), vb = getVal(b, sortKey);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return cmp(va, vb) * (sortAsc ? 1 : -1);
    });
    shownRuns = sorted;
    if (baseRuns.length && !sorted.length) {
      tbody.replaceChildren(el("tr", {}, el("td", { colspan: cols.length, class: "empty" }, t("noMatch"), " ",
        el("button", { class: "btn-sm", onclick: () => { q.value = ""; statusSel.value = ""; verdictSel.value = ""; refilter(); } }, t("clearFilters")))));
      return updateBtn();
    }
    const rowsOut = sorted.slice(0, limit).map((r) => {
      const cb = el("input", { type: "checkbox", "aria-label": `select ${r.run_id}` });
      cb.checked = state.selected.has(r.run_id);
      cb.onchange = () => { cb.checked ? state.selected.add(r.run_id) : state.selected.delete(r.run_id); saveSel(); updateBtn(); };
      const flat = flatById.get(r.run_id) || {};
      const delta = r.delta || {};
      const note = el("td", { class: "clip", title: r.note || "", style: "cursor:pointer" }, r.note || "—");
      note.onclick = () => { note.classList.toggle("clip"); note.classList.toggle("wrap"); };
      return el("tr", {},
        el("td", {}, cb),
        el("td", {}, rbRunLink(r.run_id), r.has_prereg ? el("span", { class: "tag", style: "margin-left:6px", title: t("hasPrereg") }, "P") : null),
        el("td", {}, el("a", { href: routeHref(`runs/${encodeURIComponent(r.experiment)}`) }, r.experiment)),
        el("td", {}, ...Object.entries(r.tags || {}).map(([k, v]) =>
          el("span", { class: "tag", style: "cursor:pointer", onclick: () => setQuery(`${k}=${v}`) }, `${k}: ${v}`))),
        el("td", {}, statusBadge(r.status)),
        el("td", {}, verdictBadge(r.verdict) || el("span", { style: "color:var(--text-muted)" }, "—")),
        ...metricCols.map((m) => el("td", { class: "num mono" }, fmt(flat[m]), fmtDelta(delta[m], m))),
        note,
        el("td", { class: "mono", title: r.git_commit || "" }, (r.git_commit || "").slice(0, 7) || "—", r.git_dirty ? el("span", { class: "tag", style: "margin-left:6px" }, t("dirty")) : ""),
        el("td", { title: r.started_at || "" }, rbDate(r.started_at)),
        el("td", { class: "num" }, dur(r.elapsed_s)));
    });
    if (sorted.length > limit) {
      rowsOut.push(el("tr", {}, el("td", { colspan: cols.length }, el("button", {
        onclick: () => { limit = Infinity; renderBody(); },
      }, t("showMore", sorted.length - limit)))));
    }
    tbody.replaceChildren(...rowsOut);
    updateBtn();
  };

  q.oninput = refilter;
  statusSel.onchange = refilter;
  verdictSel.onchange = refilter;
  renderHead(); renderBody();
  setMain(
    el("h1", {}, exp || t("allRuns")),
    el("div", { class: "sub" }, t("runsSub", baseRuns.length, CFG.runs_rel || CFG.runs)),
    el("div", { class: "toolbar" }, q, statusSel, verdictSel, cmpBtn, clearBtn, hint),
    el("div", { class: "card table-wrap" }, el("table", {}, thead, tbody)),
    baseRuns.length ? null : el("div", { class: "empty" }, t("noRuns")),
  );
}

// ---------- Run detail page ----------
async function pageRun(id, tab, gen) {
  if (!state.runs.length) await loadRuns();
  const run = await api(`/api/run/${encodeURIComponent(id)}`);
  if (gen !== state.navGen) return;
  sideExperiments(run.meta.experiment);
  const tabs = ["overview", "parameters", "metrics", "log", "reports", "files"];
  const body = el("div");
  let livePaused = false;
  const livePill = el("span", { class: "live-pill" });
  const vdSlot = el("span");
  const hdr = {
    setVerdict: (v) => vdSlot.replaceChildren(...keep([verdictBadge(v)])),
    fails: 0,
    // Poll callbacks report success/failure; 3 failures in a row flip the pill to offline.
    live(ok) {
      this.fails = ok ? 0 : this.fails + 1;
      const off = this.fails >= 3;
      livePill.firstChild.textContent = off ? `○ ${t("liveOffline")}` : `● ${t("liveUpdating")}`;
    },
  };
  hdr.setVerdict(run.meta.verdict);
  let liveCtrl = null;
  if (run.status === "running") {
    const btn = el("button", { class: "btn-sm" }, t("pauseLive"));
    btn.onclick = () => { livePaused = !livePaused; btn.textContent = livePaused ? t("resumeLive") : t("pauseLive"); };
    livePill.append(document.createTextNode(`● ${t("liveUpdating")}`), btn);
    liveCtrl = livePill;
  }
  const closeBtn = run.status === "incomplete"
    ? el("button", {
        onclick: async () => {
          closeBtn.disabled = true;
          try {
            await api(`/api/run/${encodeURIComponent(id)}/close`, { method: "POST", body: JSON.stringify({ status: "partial" }) });
            showToast(t("saved"));
            route();
          } catch (e) { showToast(e.message || String(e)); } finally { closeBtn.disabled = false; }
        },
      }, t("closeRun"))
    : null;

  const inCmp = () => state.selected.has(run.run_id);
  const cmpToggle = el("button", {
    onclick: () => {
      inCmp() ? state.selected.delete(run.run_id) : state.selected.add(run.run_id);
      saveSel(); cmpToggle.textContent = inCmp() ? `✓ ${t("inCompare")}` : `+ ${t("addToCompare")}`;
    },
  }, inCmp() ? `✓ ${t("inCompare")}` : `+ ${t("addToCompare")}`);
  const pr = run.preregistration;
  const preBadge = pr
    ? (run.prereg_doc_name
      ? el("a", { class: "tag", href: routeHref(`docs/${run.prereg_doc_name}`) }, `${t("prereg")}: ${pr.file}`)
      : el("span", { class: "tag" }, `${t("prereg")}: ${pr.file}`))
    : el("span", { class: "tag", style: "color:var(--text-muted)" }, t("noPrereg"));

  setMain(
    el("div", { class: "sub" }, el("a", { href: routeHref(`runs/${encodeURIComponent(run.meta.experiment)}`) }, run.meta.experiment), ` / ${t("run")}`),
    el("h1", { class: "mono" }, run.run_id),
    el("div", { class: "toolbar" },
      statusBadge(run.status),
      vdSlot,
      liveCtrl,
      closeBtn,
      cmpToggle,
      el("button", { onclick: () => rbCopy(run.run_id) }, t("copyId")),
      preBadge,
      ...Object.entries(run.meta.tags || {}).map(([k, v]) => el("span", { class: "tag" }, `${k}: ${v}`))),
    el("div", { class: "tabs sticky-tabs" }, ...tabs.map((tb) => el("a", {
      href: routeHref(`run/${encodeURIComponent(id)}/${tb}`), class: tb === tab ? "active" : "",
    }, t("tab_" + tb)))),
    body,
  );
  const isLive = () => run.status === "running" && !livePaused;
  if (tab === "overview") return tabOverview(run, body, gen, isLive, hdr);
  if (tab === "parameters") return tabParams(run, body);
  if (tab === "metrics") return tabMetrics(run, body, gen, isLive, hdr);
  if (tab === "log") return tabLog(run, body, gen, isLive, hdr);
  if (tab === "reports") return tabReports(run, body);
  if (tab === "files") return tabFiles(run, body);
}

function tabOverview(run, body, gen, isLive, hdr) {
  const m = run.meta;
  const kv = (pairs) => el("dl", { class: "kv" }, ...pairs.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));

  // Verdict / Baseline / Note editor.
  const vdSel = el("select", {},
    el("option", { value: "" }, "—"),
    ...["accepted", "shipped", "rejected", "closed"].map((v) => {
      const o = el("option", { value: v }, t("vd_" + v));
      o.selected = m.verdict === v;
      return o;
    }));
  // Free-text input + datalist: no run is ever dropped from the choices, and the current baseline is always kept as value.
  const others = state.runs.filter((r) => r.run_id !== run.run_id);
  const ids = [...others.filter((r) => r.experiment === m.experiment), ...others.filter((r) => r.experiment !== m.experiment)].map((r) => r.run_id);
  const baseIn = el("input", { type: "text", list: "baseline-list", value: m.baseline || "", placeholder: t("baseline"), style: "max-width:220px" });
  const baseList = el("datalist", { id: "baseline-list" }, ...ids.map((v) => el("option", { value: v })));
  const noteIn = el("input", { type: "text", value: m.note || "", placeholder: t("note"), style: "min-width:180px;flex:1" });
  const saveBtn = el("button", {
    class: "primary",
    onclick: async () => {
      saveBtn.disabled = true;
      try {
        const verdict = vdSel.value || null, baseline = baseIn.value.trim() || null, note = noteIn.value;
        await api(`/api/run/${encodeURIComponent(run.run_id)}/verdict`, { method: "POST", body: JSON.stringify({ verdict, baseline, note }) });
        Object.assign(m, { verdict, baseline, note });
        const cached = state.runs.find((r) => r.run_id === run.run_id);
        if (cached) Object.assign(cached, { verdict, baseline, note });
        hdr.setVerdict(verdict);
        showToast(t("saved"));
      } catch (e) { showToast(e.message || String(e)); } finally { saveBtn.disabled = false; }
    },
  }, t("save"));
  noteIn.onkeydown = (e) => { if (e.key === "Enter") saveBtn.click(); };

  // Summary card with expandable overflow (never silently drops keys > 40).
  const flatSum = Object.entries(flatten(run.summary || {}));
  const delta = run.delta || {};
  const sumCard = el("div", { class: "card pad" });
  const renderSummary = (limit) => {
    const shown = limit ? flatSum.slice(0, limit) : flatSum;
    const more = limit && flatSum.length > limit
      ? el("button", { style: "margin-top:10px", onclick: () => renderSummary(0) }, t("showMore", flatSum.length - limit))
      : null;
    sumCard.replaceChildren(...keep([
      el("h2", { style: "margin-top:0" }, t("summary")),
      flatSum.length
        ? kv(shown.map(([k, v]) => [k, el("span", { class: "mono" }, fmt(v), fmtDelta(delta[k], k))]))
        : el("div", { class: "empty" }, t("noSummary")),
      more,
    ]));
  };
  renderSummary(40);

  const pr = run.preregistration;
  body.append(
    el("div", { class: "card pad", style: "margin-bottom:14px" },
      el("div", { class: "toolbar", style: "margin:0" },
        el("label", {}, `${t("colVerdict")}: `, vdSel),
        el("label", {}, `${t("baseline")}: `, baseIn, baseList),
        noteIn, saveBtn)),
    pr ? el("details", { class: "card pad card-details", open: true, style: "margin-bottom:14px" },
      el("summary", {}, `${t("prereg")} (${pr.file})`), md(pr.text)) : null,
    el("div", { class: "grid2" },
      el("div", { class: "card pad" }, el("h2", { style: "margin-top:0" }, t("colRun")), kv([
        [t("started"), (m.started_at || "").replace("T", " ")],
        [t("duration"), dur(run.summary.elapsed_s)],
        [t("baseline"), m.baseline ? el("a", { href: routeHref(`run/${encodeURIComponent(m.baseline)}`), class: "mono" }, m.baseline) : "—"],
        ["Git commit", el("span", { class: "mono" }, m.git_commit || "—")],
        ["Git dirty", m.git_dirty ? t("dirtyYes") : t("no")],
        [t("command"), el("span", { class: "mono" }, (m.argv || []).join(" "))],
        ["Python", (m.python || "").split(" ")[0]],
        [t("host"), [m.host, m.platform, m.pid ? `pid ${m.pid}` : null].filter(Boolean).join(" · ")],
        [t("packages"), Object.entries(m.packages || {}).map(([k, v]) => `${k} ${v}`).join(", ") || "—"],
      ])),
      sumCard),
    pr ? null : el("div", { class: "card pad", style: "margin-top:14px" }, el("div", { class: "empty" }, t("noPrereg"))));

  if (run.status === "running") {
    setLivePoll(async () => {
      if (!isLive() || gen !== state.navGen) return;
      try {
        const fresh = await api(`/api/run/${encodeURIComponent(run.run_id)}`);
        if (gen !== state.navGen) return;
        hdr.live(true);
        if (fresh.status !== "running") { clearLivePoll(); route(); }
      } catch { hdr.live(false); }
    }, 3000);
  }
}

function tabParams(run, body) {
  const flat = flatten(run.config);
  const entries = Object.entries(flat);
  const q = el("input", { type: "search", placeholder: t("filterParams"), style: "width:260px" });
  const tbody = el("tbody");
  const render = () => {
    const f = q.value.toLowerCase();
    const rows = entries.filter(([k, v]) => `${k} ${fmt(v)}`.toLowerCase().includes(f));
    tbody.replaceChildren(...(rows.length
      ? rows.map(([k, v]) => el("tr", {}, el("td", { class: "mono" }, k), el("td", { class: "wrap mono" }, fmt(v))))
      : [el("tr", {}, el("td", { colspan: 2, class: "empty" }, entries.length ? t("noMatch") : t("noParams")))]));
  };
  q.oninput = render; render();
  body.append(
    el("div", { class: "toolbar" }, q, el("span", { class: "sub", style: "margin:0" }, t("nParams", entries.length)),
      el("button", { onclick: () => rbCopy(JSON.stringify(run.config, null, 2)) }, t("copyJson"))),
    el("div", { class: "card scroll" }, el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, t("parameter")), el("th", {}, t("value")))), tbody)),
  );
}

// Metrics: rows from metrics.jsonl -> filters, pivot heatmap (last/max/min), step curves, raw table + live polling.
async function tabMetrics(run, body, gen, isLive, hdr) {
  let rows = await api(`/api/run/${encodeURIComponent(run.run_id)}/metrics`);
  if (gen !== state.navGen) return;
  const rootBox = el("div");
  body.append(rootBox);

  let st = null, redraw = null, lastSig = "", curDims = [];
  const sigOf = () => JSON.stringify([[...new Set(rows.flatMap(Object.keys))].sort(),
    curDims.map((d) => [...new Set(rows.map((r) => r[d]).filter((v) => v !== undefined))].sort(cmp))]);
  function rebuild() {
    if (!rows.length) return rootBox.replaceChildren(el("div", { class: "empty" }, t("noMetrics")));
    const cols = [...new Set(rows.flatMap(Object.keys))].filter((c) => c !== "_t");
    const uniq = (c) => [...new Set(rows.map((r) => r[c]).filter((v) => v !== undefined))];
    const isNum = (c) => rows.every((r) => r[c] === undefined || r[c] === null || typeof r[c] === "number");
    const stepKey = ["step", "epoch", "global_step"].find((k) => cols.includes(k));
    // Dimensions: explicit meta.dims + logged context_keys (fixes float hyperparams like lr=0.003!).
    const explicitDims = new Set([
      ...(run.meta.dims || []),
      ...(run.meta.context_keys || []),
      ...Object.keys(run.config.grid || {}).map((k) => (k === "seeds" ? "seed" : k)),
    ]);
    const dims = cols.filter((c) => {
      if (c === stepKey) return false;
      if (!isNum(c)) return true;
      if (explicitDims.has(c) || c === "seed") return true;
      if (explicitDims.size > 0) return false;
      const u = uniq(c);
      return u.length <= 12 && u.length < rows.length && u.every(Number.isInteger);
    });
    const metrics = cols.filter((c) => isNum(c) && !dims.includes(c));
    curDims = dims;
    const key = `pivot:${run.meta.experiment}`;
    const saved = sget(key, {});
    const pick = (want, pool, fallback) => (pool.includes(want) ? want : fallback);
    if (!st) {
      const colDim = pick(saved.col, dims, dims.includes("features") ? "features" : dims.find((d) => d !== "seed"));
      st = {
        col: colDim,
        rows: (saved.rows || dims.filter((d) => d !== "seed" && d !== colDim)).filter((d) => dims.includes(d)),
        value: pick(saved.value, metrics, metrics.find((m) => /roc_auc|acc|ap$/.test(m)) || metrics[0]),
        agg: ["last", "max", "min"].includes(saved.agg) ? saved.agg : "last",
        filters: {}, known: {}, sortCol: null, sortAsc: true, lower: undefined, logY: false,
      };
    } else {
      const pv = st.value;
      st.value = pick(st.value, metrics, metrics[0]);
      if (st.value !== pv) st.lower = undefined;
      st.col = pick(st.col, dims, dims[0]);
      st.rows = st.rows.filter((d) => dims.includes(d) && d !== st.col);
    }
    const persist = () => sset(key, { col: st.col, rows: st.rows, value: st.value, agg: st.agg });

    const filterBox = el("div", { class: "controls" });
    for (const d of dims) {
      const vals = uniq(d).sort(cmp);
      const keys = vals.map(String);
      if (!st.filters[d]) { st.filters[d] = new Set(keys); st.known[d] = new Set(keys); }
      else for (const k of keys) if (!st.known[d].has(k)) { st.known[d].add(k); st.filters[d].add(k); } // new values start enabled
      const chips = [];
      const sync = () => { for (const [c, k] of chips) { const on = st.filters[d].has(k); c.classList.toggle("on", on); c.setAttribute("aria-checked", String(on)); } draw(); };
      const only = (k) => { st.filters[d] = new Set([k]); sync(); };
      for (const v of vals) {
        const k = String(v), on = st.filters[d].has(k);
        const c = el("span", { class: "chip" + (on ? " on" : ""), role: "switch", tabindex: "0", "aria-checked": String(on), title: "Alt+click / double-click: only" }, fmt(v));
        const toggle = () => { st.filters[d].has(k) ? st.filters[d].delete(k) : st.filters[d].add(k); sync(); };
        c.onclick = (e) => (e.altKey ? only(k) : toggle());
        c.ondblclick = () => only(k);
        c.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); } };
        chips.push([c, k]);
      }
      filterBox.append(el("label", {}, d,
        el("button", { class: "btn-sm", onclick: () => { st.filters[d] = new Set(keys); sync(); } }, t("all")),
        el("button", { class: "btn-sm", onclick: () => { st.filters[d] = new Set(); sync(); } }, t("noneBtn")),
        el("div", { class: "chips" }, ...chips.map(([c]) => c))));
    }
    const filtered = () => rows.filter((r) => dims.every((d) => r[d] === undefined || st.filters[d].has(String(r[d]))));

    const sel = (opts, val, onch, multiple, labelFn = (o) => o) => {
      const s = el("select", multiple ? { multiple: true, size: Math.min(opts.length, 5) } : {},
        ...opts.map((o) => { const op = el("option", { value: o }, labelFn(o)); op.selected = multiple ? val.includes(o) : o === val; return op; }));
      s.onchange = () => onch(multiple ? [...s.selectedOptions].map((o) => o.value) : s.value);
      return s;
    };
    const rowChips = el("div", { class: "chips" });
    const renderRowChips = () => rowChips.replaceChildren(...dims.map((d) => {
      const dis = d === st.col, on = !dis && st.rows.includes(d);
      const c = el("span", { class: "chip" + (on ? " on" : ""), role: "switch", tabindex: "0", "aria-checked": String(on), "aria-disabled": String(dis),
        style: dis ? "opacity:.4;cursor:not-allowed" : "" }, d);
      const toggle = () => { if (dis) return; st.rows = dims.filter((x) => (x === d ? !on : st.rows.includes(x))); persist(); renderRowChips(); draw(); };
      c.onclick = toggle;
      c.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); } };
      return c;
    }));
    renderRowChips();
    const lower = () => st.lower ?? rbLower(st.value);
    const dirBtn = el("button", { class: "btn-sm", onclick: () => { st.lower = !lower(); dirBtn.textContent = lower() ? t("lowerBetter") : t("higherBetter"); draw(); } },
      lower() ? t("lowerBetter") : t("higherBetter"));
    const pivotBox = el("div"), chartBox = el("div"), tableBox = el("div");
    const controls = el("div", { class: "controls" },
      el("label", {}, t("value"), sel(metrics, st.value, (v) => { st.value = v; st.lower = undefined; dirBtn.textContent = lower() ? t("lowerBetter") : t("higherBetter"); persist(); draw(); })),
      dims.length ? el("label", {}, t("columns"), sel(dims, st.col, (v) => { st.col = v; st.rows = st.rows.filter((r) => r !== v); persist(); renderRowChips(); draw(); })) : null,
      dims.length ? el("label", {}, t("rowsMulti"), rowChips) : null,
      dims.length ? dirBtn : null,
      stepKey ? el("label", {}, t("stepAgg"), sel(["last", "max", "min"], st.agg, (v) => { st.agg = v; persist(); draw(); }, false, (o) => t("agg_" + o))) : null);

    function pivotRows(data) {
      const withVal = data.filter((r) => Number.isFinite(r[st.value]));
      if (!stepKey) return { rows: withVal, aggTag: "" };
      const noStep = withVal.filter((r) => r[stepKey] === undefined);
      if (noStep.length && st.agg === "last") return { rows: noStep, aggTag: "" };
      const best = new Map();
      for (const r of withVal) {
        if (r[stepKey] === undefined) continue;
        const k = dims.map((d) => String(r[d])).join("\u0000"), p = best.get(k);
        if (!p) { best.set(k, r); continue; }
        if (st.agg === "last" && r[stepKey] >= p[stepKey]) best.set(k, r);
        else if (st.agg === "max" && r[st.value] > p[st.value]) best.set(k, r);
        else if (st.agg === "min" && r[st.value] < p[st.value]) best.set(k, r);
      }
      const tag = st.agg === "last" ? t("lastStep") : st.agg === "max" ? t("maxStep") : t("minStep");
      return { rows: [...best.values()], aggTag: tag };
    }

    function drawPivot(rowsIn) {
      if (!st.value) return pivotBox.replaceChildren(el("div", { class: "empty" }, t("noNumeric")));
      if (!dims.length) return pivotBox.replaceChildren();
      const { rows: data, aggTag } = pivotRows(rowsIn);
      const rk = (r) => JSON.stringify(st.rows.map((d) => r[d] ?? null));
      const colVals = [...new Set(data.map((r) => r[st.col]))].sort(cmp);
      const groups = new Map();
      for (const r of data) {
        if (!Number.isFinite(r[st.value])) continue;
        const k = rk(r);
        if (!groups.has(k)) groups.set(k, { rowVals: st.rows.map((d) => r[d]), cells: new Map() });
        const g = groups.get(k).cells, c = String(r[st.col]);
        if (!g.has(c)) g.set(c, []);
        g.get(c).push(r[st.value]);
      }
      const keys = [...groups.keys()].sort((a, b) => {
        const va = groups.get(a).rowVals, vb = groups.get(b).rowVals;
        for (let i = 0; i < va.length; i++) { const d = cmp(va[i], vb[i]); if (d !== 0) return d; }
        return 0;
      });
      const stats = (xs) => {
        const n = xs.length, m = xs.reduce((a, b) => a + b, 0) / n;
        const sd = n > 1 ? Math.sqrt(xs.reduce((a, b) => a + (b - m) ** 2, 0) / (n - 1)) : 0;
        return { n, m, sd };
      };
      const all = keys.flatMap((k) => [...groups.get(k).cells.values()].map((xs) => stats(xs).m));
      if (!all.length) {
        return pivotBox.replaceChildren(el("h2", {}, t("pivotTitle", st.value) + aggTag), el("div", { class: "empty" }, t("noDataInFilter")));
      }
      const lo = Math.min(...all), hi = Math.max(...all);
      const table = el("table", {},
        el("thead", {}, el("tr", {}, ...st.rows.map((d) => el("th", {}, d)), ...colVals.map((c) => el("th", { class: "num" }, `${st.col} = ${fmt(c)}`)))),
        el("tbody", {}, ...keys.map((k) => {
          const g = groups.get(k);
          return el("tr", {}, ...g.rowVals.map((v) => el("td", { class: "mono" }, fmt(v))), ...colVals.map((c) => {
            const xs = g.cells.get(String(c));
            if (!xs) return el("td", { class: "num" }, "—");
            const s = stats(xs);
            let tt = hi > lo ? (s.m - lo) / (hi - lo) : 0.5;
            if (lower()) tt = 1 - tt;
            const col = rampColor(tt);
            const td = el("td", { class: "heat" + (hi > lo && s.m === (lower() ? lo : hi) ? " best-cell" : ""), tabindex: "0", style: `background:${col.bg};color:${col.fg}` }, s.m.toFixed(3));
            const tipNodes = () => [el("div", { class: "v" }, `${s.m.toFixed(4)} ± ${s.sd.toFixed(4)}`),
              el("div", { class: "l" }, t("meanStd", st.value, s.n)),
              el("div", { class: "l" }, [...st.rows.map((d, i) => `${d}=${fmt(g.rowVals[i])}`), `${st.col}=${fmt(c)}`].join(", "))];
            td.onpointermove = (e) => showTip(e, tipNodes());
            td.onpointerleave = hideTip;
            td.onfocus = () => { const r = td.getBoundingClientRect(); showTip({ clientX: r.right, clientY: r.bottom }, tipNodes()); };
            td.onblur = hideTip;
            return td;
          }));
        })));
      const [c0, c1] = [rampColor(0).bg, rampColor(1).bg];
      pivotBox.replaceChildren(
        el("h2", {}, t("pivotTitle", st.value) + aggTag),
        el("div", { class: "card scroll" }, table),
        el("div", { class: "legend-ramp" }, el("span", {}, fmt(lower() ? hi : lo)), el("span", { class: "bar", style: `background:linear-gradient(90deg,${c0},${c1})` }), el("span", {}, fmt(lower() ? lo : hi)),
          el("span", {}, t("hoverHint"))),
      );
    }

    function drawChart(data) {
      if (!stepKey || !st.value) return chartBox.replaceChildren();
      const series = new Map(), labels = new Map();
      for (const r of data) {
        if (!Number.isFinite(r[st.value]) || !Number.isFinite(r[stepKey])) continue;
        const k = st.rows.map((d) => `${d}=${fmt(r[d])}`).join(", ") || st.value;
        const key = JSON.stringify(st.rows.map((d) => r[d] ?? null));
        if (!labels.has(key)) labels.set(key, k);
        if (!series.has(key)) series.set(key, []);
        series.get(key).push([r[stepKey], r[st.value]]);
      }
      for (const [k, arr] of series) {
        const acc = new Map();
        for (const [x, y] of arr) { const a = acc.get(x) || [0, 0]; a[0] += y; a[1] += 1; acc.set(x, a); }
        series.set(k, [...acc].map(([x, [sum, n]]) => [x, sum / n]));
      }
      const names = [...series.keys()].sort(cmp).slice(0, 8);
      if (!names.length) return chartBox.replaceChildren();
      const W = 760, H = 280, L = 52, R = 12, T = 12, B = 28;
      const pts = names.flatMap((n) => series.get(n));
      const x0 = Math.min(...pts.map((p) => p[0])), x1 = Math.max(...pts.map((p) => p[0]));
      const y0 = Math.min(...pts.map((p) => p[1])), y1 = Math.max(...pts.map((p) => p[1]));
      const log = st.logY && y0 > 0;
      const f = log ? Math.log10 : (v) => v;
      let ya = f(y0), yb = f(y1);
      const pad = (yb - ya) * 0.05 || Math.abs(ya) * 0.05 || 1;
      ya -= pad; yb += pad;
      const sx = (x) => L + (x1 > x0 ? (x - x0) / (x1 - x0) : 0.5) * (W - L - R);
      const sy = (y) => T + (1 - (f(y) - ya) / (yb - ya)) * (H - T - B);
      const NS = "http://www.w3.org/2000/svg";
      const s = (tag, attrs) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${st.value} vs ${stepKey}` });
      const grid = s("g", { class: "grid" }), axis = s("g", { class: "axis" });
      for (let i = 0; i <= 4; i++) {
        const e = ya + (yb - ya) * i / 4, v = log ? 10 ** e : e, y = sy(v);
        grid.append(s("line", { x1: L, x2: W - R, y1: y, y2: y }));
        const tx = s("text", { x: L - 6, y: y + 4, "text-anchor": "end" }); tx.textContent = fmt(v); axis.append(tx);
      }
      for (const v of x1 > x0 ? [0, 1, 2, 3, 4].map((i) => x0 + (x1 - x0) * i / 4) : [x0]) {
        const tx = s("text", { x: sx(v), y: H - 8, "text-anchor": "middle" });
        tx.textContent = fmt(v); axis.append(tx);
      }
      svg.append(grid, axis);
      names.forEach((n, i) => {
        const p = series.get(n).sort((a, b) => a[0] - b[0]);
        svg.append(s("path", {
          d: p.map((q, j) => `${j ? "L" : "M"}${sx(q[0]).toFixed(1)},${sy(q[1]).toFixed(1)}`).join(""),
          fill: "none", stroke: `var(--series-${i + 1})`, "stroke-width": 2, "stroke-linejoin": "round",
        }));
      });
      const cross = s("line", { y1: T, y2: H - B, stroke: "var(--text-muted)", "stroke-width": 1, visibility: "hidden" });
      svg.append(cross);
      const hit = s("rect", { x: L, y: T, width: W - L - R, height: H - T - B, fill: "transparent" });
      hit.addEventListener("pointermove", (e) => {
        const b = svg.getBoundingClientRect(), x = x0 + ((e.clientX - b.left) * W / b.width - L) / (W - L - R) * (x1 - x0);
        const xs = [...new Set(pts.map((p) => p[0]))], nx = xs.reduce((a, c) => Math.abs(c - x) < Math.abs(a - x) ? c : a, xs[0]);
        cross.setAttribute("x1", sx(nx)); cross.setAttribute("x2", sx(nx)); cross.setAttribute("visibility", "visible");
        showTip(e, [el("div", { class: "l" }, `${stepKey} = ${fmt(nx)}`), ...names.map((n, i) => {
          const q = series.get(n).find((p) => p[0] === nx);
          return el("div", {}, el("i", { style: `display:inline-block;width:12px;height:2px;margin-right:6px;vertical-align:middle;background:var(--series-${i + 1})` }),
            el("b", {}, q ? fmt(q[1]) : "—"), el("span", { class: "l" }, ` ${labels.get(n)}`));
        })]);
      });
      hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
      svg.append(hit);
      const logCb = el("input", { type: "checkbox" });
      logCb.checked = !!st.logY; logCb.onchange = () => { st.logY = logCb.checked; draw(); };
      chartBox.replaceChildren(el("h2", {}, t("byStep", st.value, stepKey)),
        y0 > 0 ? el("label", { style: "font-size:12px" }, logCb, ` ${t("logScale")}`) : null, el("div", { class: "card pad chart" }, svg,
        names.length > 1 ? el("div", { class: "legend" }, ...names.map((n, i) => el("span", {}, el("i", { style: `background:var(--series-${i + 1})` }), labels.get(n)))) : null,
        series.size > 8 ? el("div", { class: "sub" }, t("firstSeries", series.size)) : null));
    }

    function drawTable(data) {
      const prevTop = tableBox.querySelector(".scroll")?.scrollTop || 0;
      const box = el("div", { class: "card scroll" });
      const render = () => {
        const { sortCol, sortAsc: asc } = st;
        const d = sortCol ? [...data].sort((a, b) => cmp(a[sortCol], b[sortCol]) * (asc ? 1 : -1)) : data;
        box.replaceChildren(el("table", {},
          el("thead", {}, el("tr", {}, ...cols.map((c) => el("th", {
            class: "sortable" + (metrics.includes(c) ? " num" : ""),
            onclick: () => { st.sortAsc = st.sortCol === c ? !st.sortAsc : true; st.sortCol = c; render(); },
          }, c + (sortCol === c ? (asc ? " ▲" : " ▼") : ""))))),
          el("tbody", {}, ...d.slice(0, 2000).map((r) => el("tr", {}, ...cols.map((c) =>
            el("td", { class: metrics.includes(c) ? "num" : "mono" }, fmt(r[c]))))))));
      };
      render();
      tableBox.replaceChildren(el("h2", {}, t("rowsTitle", data.length)), box);
      box.scrollTop = prevTop;
    }

    function draw() { const d = filtered(); drawPivot(d); drawChart(d); drawTable(d); }
    rootBox.replaceChildren(el("div", { class: "card pad" }, filterBox, controls), pivotBox, chartBox, tableBox);
    redraw = draw;
    draw();
    lastSig = sigOf();
  }

  rebuild();
  if (run.status === "running") {
    setLivePoll(async () => {
      if (!isLive() || gen !== state.navGen) return;
      const ae = document.activeElement;
      if (ae && ae.tagName === "SELECT" && rootBox.contains(ae)) return; // don't yank an open dropdown
      try {
        const inc = await api(`/api/run/${encodeURIComponent(run.run_id)}/metrics?offset=${rows.length}`);
        if (gen !== state.navGen) return;
        hdr.live(true);
        if (inc.rows && inc.rows.length) {
          rows = rows.concat(inc.rows);
          // shortcut: dims/metric classification is only re-derived when columns or dim values change.
          if (redraw && st && sigOf() === lastSig) redraw(); else rebuild();
        }
      } catch { hdr.live(false); }
    }, 3000);
  }
}

async function tabLog(run, body, gen, isLive, hdr) {
  const MAX = 512 * 1024; // keep only the tail of a live log
  const autoScroll = el("input", { type: "checkbox", id: "log-as" });
  autoScroll.checked = true;
  const filter = el("input", { type: "search", placeholder: t("filterLog"), style: "width:220px" });
  const pre = el("pre", { class: "raw", style: "max-height:72vh" });
  const wrap = el("div", { class: "card" }, pre);
  let buf = "", head = "";
  const full = () => head + buf;
  const render = () => {
    const f = filter.value.trim().toLowerCase();
    pre.textContent = f ? full().split("\n").filter((l) => l.toLowerCase().includes(f)).join("\n") : full();
    if (autoScroll.checked) pre.scrollTop = pre.scrollHeight;
  };
  filter.oninput = render;
  pre.onscroll = () => { autoScroll.checked = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 12; };
  const download = () => {
    const a = el("a", { href: URL.createObjectURL(new Blob([full()], { type: "text/plain" })), download: "stdout.log" });
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  body.append(el("div", { class: "toolbar" }, autoScroll, el("label", { for: "log-as" }, t("autoScroll")), filter,
    el("button", { onclick: () => rbCopy(full()) }, t("copy")), el("button", { onclick: download }, t("download"))), wrap);

  let offset = null;
  const pull = async () => {
    const q = offset == null ? "?tail=65536" : `?offset=${offset}`;
    const r = await api(`/api/run/${encodeURIComponent(run.run_id)}/log${q}`);
    if (gen !== state.navGen) return;
    if (!r.exists) {
      wrap.replaceChildren(el("div", { class: "empty" }, t("noLog")));
      return;
    }
    if (!pre.parentNode) wrap.replaceChildren(pre);
    if (offset == null) { head = r.truncated ? "… (truncated) …\n" : ""; buf = r.text; }
    else if (r.text) buf += r.text;
    if (buf.length > MAX) { buf = buf.slice(-MAX); head = "… (truncated) …\n"; }
    offset = r.offset;
    render();
  };
  try { await pull(); } catch (e) { wrap.replaceChildren(el("div", { class: "empty" }, e.message || String(e))); }
  if (run.status === "running") {
    setLivePoll(async () => {
      if (!isLive() || gen !== state.navGen) return;
      try { await pull(); hdr.live(true); } catch { hdr.live(false); }
    }, 2000);
  }
}

function tabReports(run, body) {
  const names = Object.keys(run.reports);
  if (!names.length) return body.append(el("div", { class: "empty" }, t("noReports")));
  if (names.length === 1) return body.append(el("h2", {}, names[0]), el("div", { class: "card pad" }, md(run.reports[names[0]])));
  const tabsBox = el("div", { class: "tabs" }), view = el("div", { class: "card pad" });
  const show = (n) => {
    for (const a of tabsBox.children) a.classList.toggle("active", a.textContent === n);
    view.replaceChildren(md(run.reports[n]));
  };
  tabsBox.append(...names.map((n) => el("a", {
    role: "tab", tabindex: "0", style: "cursor:pointer", onclick: () => show(n),
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(n); } },
  }, n)));
  body.append(tabsBox, view);
  show(names[0]);
}

function tabFiles(run, body) {
  const view = el("div", { class: "files-view" });
  const rows = new Map();
  const open = async (f) => {
    for (const [name, tr] of rows) tr.classList.toggle("active", name === f);
    let text = null, content;
    try {
      text = (await api(`/api/run/${encodeURIComponent(run.run_id)}/file/${f.split("/").map(encodeURIComponent).join("/")}`)).text;
      content = el("pre", { class: "raw" }, text);
    } catch (e) {
      // 4xx = the server refused to show it (binary / missing); anything else is a real failure.
      content = el("div", { class: "empty" }, /^4\d\d$/.test(e.message) ? t("binaryFile") : e.message || String(e));
    }
    view.replaceChildren(
      el("div", { class: "toolbar" }, el("h2", { style: "margin:0;flex:1" }, f),
        text != null ? el("button", { class: "btn-sm", onclick: () => rbCopy(text) }, t("copy")) : null,
        el("button", { class: "btn-sm", onclick: () => { view.replaceChildren(); for (const tr of rows.values()) tr.classList.remove("active"); } }, t("close"))),
      el("div", { class: "card" }, content));
  };
  const baseRel = run.dir_rel || (CFG.runs_rel ? `${CFG.runs_rel}/${run.run_id}` : null);
  const dataLink = (f) => DATA_RE.test(f) && baseRel
    ? el("a", { href: routeHref(`data/${encodeURIComponent(`${baseRel}/${f}`)}`), class: "tag" }, t("openInData"))
    : null;
  for (const f of run.files) {
    const sz = run.file_sizes?.[f];
    rows.set(f, el("tr", {}, el("td", {}, el("button", { class: "link-btn mono", onclick: () => open(f) }, f), " ", dataLink(f)),
      el("td", { class: "num" }, rbSize(sz))));
  }
  body.append(el("div", { class: "files-split" },
    el("div", { class: "card files-list" }, el("table", {}, el("tbody", {}, ...rows.values()))), view));
}
