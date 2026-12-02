"use strict";

// ---------- Multi-project Research Hub ----------
const VERDICTS = ["accepted", "rejected", "closed", "shipped"];
const vdLabel = (k) => { const v = t("vd_" + k); return v === "vd_" + k ? k : v; };
const vdPill = (k, n) => el("span", { class: `verdict verdict-${VERDICTS.includes(k) ? k : "closed"}` }, n ? `${n} ${vdLabel(k)}` : vdLabel(k));
const when = (iso) => (iso ? iso.replace("T", " ").slice(0, 16) : "—");
const pBase = (slug) => `#/p/${encodeURIComponent(slug)}`;
let hubTimer = null, searchSeq = 0, hubSideQ = "";
addEventListener("hashchange", () => clearTimeout(hubTimer));

async function removeProject(c) {
  if (!confirm(t("hubRemoveConfirm", c.title))) return;
  try {
    await api("/api/hub/projects/remove", { method: "POST", body: JSON.stringify({ path: c.path }) });
    route();
  } catch (e) {
    showToast(el("div", {}, statusBadge("failed"), " ", `${t("error")}: ${e.message}`), 6000);
  }
}

function projectCard(c) {
  const base = pBase(c.slug);
  const rm = el("button", { class: "btn-sm hub-card-interactive", title: t("hubRemove"), "aria-label": t("hubRemove"), onclick: () => removeProject(c) }, "×");
  const title = el("a", { class: "hub-card-title hub-card-link", href: `${base}/runs` }, c.title);
  if (c.error) {
    return el("div", { class: "hub-card hub-card-error" },
      el("div", { class: "hub-card-head" }, title, rm),
      el("div", { class: "hub-card-path mono", title: c.path }, c.path),
      el("div", { class: "alert alert-critical", style: "margin:0;white-space:normal" }, c.error));
  }
  const live = c.running > 0 ? el("span", { class: "live-pill" }, `● ${c.running} ${t("st_running")}`) : null;
  const metricInner = c.primary_metric && c.best_value != null
    ? [el("span", { class: "mono", style: "color:var(--text-secondary)" }, c.primary_metric), el("b", { class: "mono" }, fmt(c.best_value))]
    : null;
  const bestBox = metricInner && (c.best_run_id
    ? el("a", { class: "hub-card-metric hub-card-interactive", style: "color:inherit;text-decoration:none", href: `${base}/run/${encodeURIComponent(c.best_run_id)}`, title: t("hubBest") }, ...metricInner)
    : el("div", { class: "hub-card-metric" }, ...metricInner));
  const verdictPills = Object.entries(c.verdicts || {}).map(([k, n]) => vdPill(k, n));
  const expTags = (c.experiments || []).slice(0, 4).map((e) =>
    el("a", { class: "tag hub-card-interactive", href: `${base}/runs/${encodeURIComponent(e)}` }, e));
  const extra = (c.n_experiments || 0) - 4;
  if (extra > 0) expTags.push(el("span", { class: "tag" }, t("hubMoreExps", extra)));
  const stats = [
    t("nRuns", c.total_runs),
    ...["ok", "failed", "incomplete", "partial"].filter((s) => c[s]).map((s) => `${c[s]} ${t("st_" + s)}`),
  ].join(" · ");

  return el("div", { class: "hub-card" },
    el("div", { class: "hub-card-head" }, title, el("span", { style: "display:flex;gap:6px;align-items:center" }, live, rm)),
    el("div", { class: "hub-card-path mono", title: c.path }, c.path),
    bestBox,
    (verdictPills.length || expTags.length) ? el("div", { class: "toolbar", style: "margin:0;gap:5px" }, ...verdictPills, ...expTags) : null,
    el("div", { class: "hub-card-foot" }, el("span", {}, stats), el("span", {}, when(c.last_activity))),
  );
}

function hubSidebar(projects, mode) {
  const list = el("div");
  const withFilter = projects.length > 6;
  const renderList = () => {
    const q = withFilter ? hubSideQ.trim().toLowerCase() : "";
    list.replaceChildren(...projects
      .filter((p) => !q || p.title.toLowerCase().includes(q) || p.slug.toLowerCase().includes(q))
      .map((p) => el("a", { href: `${pBase(p.slug)}/runs`, title: p.path },
        el("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, p.title),
        el("span", { class: "count" }, p.running ? `● ${p.running}` : p.total_runs))));
  };
  const link = (href, label, key, count) => el("a", { href, class: mode === key ? "active" : "" },
    el("span", {}, label), count != null ? el("span", { class: "count" }, count) : null);
  renderList();
  setSide(
    el("h4", {}, t("hubTitle")),
    link("#/hub", t("hubAll"), undefined, projects.length),
    link("#/hub/active", t("hubActive"), "active", projects.filter((p) => p.running > 0).length),
    link("#/hub/experiments", t("hubAllRuns"), "experiments"),
    link("#/hub/docs", t("hubAllDocs"), "docs"),
    el("h4", {}, t("hubProjects")),
    withFilter ? el("input", {
      type: "search", class: "side-filter", placeholder: t("filterSidebar"), value: hubSideQ,
      oninput: (e) => { hubSideQ = e.target.value; renderList(); },
    }) : null,
    list,
  );
}

// Filter bar + sortable table shared by the "All experiments" and "Registry & Docs" pages.
function overviewTable({ projects, rows, cols, extraFilters = [], match }) {
  const qIn = el("input", { type: "search", placeholder: t("filterRuns"), style: "flex:1;min-width:200px" });
  const projSel = el("select", {}, el("option", { value: "" }, t("colProject")),
    ...projects.map((p) => el("option", { value: p.slug }, p.title)));
  const body = el("div");
  let sort = null;
  const render = () => {
    const q = qIn.value.trim().toLowerCase();
    let shown = rows.filter((r) => (!projSel.value || r.project === projSel.value) && match(r, q));
    if (sort) {
      const col = cols[sort.i];
      shown = [...shown].sort((a, b) => (sort.asc ? 1 : -1) * cmp(col.val(a), col.val(b)));
    }
    body.replaceChildren(shown.length
      ? el("div", { class: "card table-wrap" }, el("table", {},
        el("thead", {}, el("tr", {}, ...cols.map((c, i) => el("th", {
          class: "sortable", title: c.label, onclick: () => { sort = { i, asc: sort?.i === i ? !sort.asc : false }; render(); },
        }, c.label, sort?.i === i ? (sort.asc ? " ▲" : " ▼") : "")))),
        el("tbody", {}, ...shown.map((r) => el("tr", {}, ...cols.map((c) => el("td", {}, c.cell(r))))))))
      : el("div", { class: "empty" }, t("noMatch")));
  };
  qIn.oninput = render; projSel.onchange = render;
  for (const f of extraFilters) f.addEventListener("change", render);
  render();
  return [el("div", { class: "hub-search-bar" }, qIn, projSel, ...extraFilters), body];
}

function hubExperiments(projects, ov) {
  const statuses = ["running", "ok", "failed", "partial", "incomplete"];
  const stSel = el("select", {}, el("option", { value: "" }, t("allStatuses")), ...statuses.map((s) => el("option", { value: s }, t("st_" + s))));
  const cols = [
    { label: t("colProject"), val: (e) => e.project_title, cell: (e) => el("a", { href: `${pBase(e.project)}/runs` }, e.project_title) },
    { label: t("colExperiment"), val: (e) => e.experiment,
      cell: (e) => el("a", { href: `${pBase(e.project)}/runs${e.experiment ? "/" + encodeURIComponent(e.experiment) : ""}` }, e.experiment || "—") },
    { label: t("colRuns"), val: (e) => e.runs, cell: (e) => e.runs },
    { label: t("colStatus"), val: (e) => e.running * 1e6 + e.failed * 1e3 + e.ok,
      cell: (e) => el("span", { style: "display:inline-flex;gap:6px" }, ...statuses.filter((s) => e[s]).map((s) => el("span", {}, statusBadge(s), ` ${e[s]}`))) },
    { label: t("colVerdict"), val: (e) => Object.keys(e.verdicts).join(","),
      cell: (e) => el("span", { style: "display:inline-flex;gap:4px" }, ...Object.entries(e.verdicts).map(([k, n]) => vdPill(k, n))) },
    { label: t("colBest"), val: (e) => e.best_value,
      cell: (e) => (e.best_value == null ? "—" : el("a", { class: "mono", href: `${pBase(e.project)}/run/${encodeURIComponent(e.best_run_id)}` }, `${e.primary_metric} ${fmt(e.best_value)}`)) },
    { label: t("hasPrereg"), val: (e) => +e.has_prereg, cell: (e) => (e.has_prereg ? "✓" : "—") },
    { label: t("colLast"), val: (e) => e.last_activity, cell: (e) => when(e.last_activity) },
  ];
  const [bar, body] = overviewTable({
    projects, rows: ov.experiments, cols, extraFilters: [stSel],
    match: (e, q) => (!stSel.value || e[stSel.value] > 0) && (!q || `${e.experiment} ${e.project_title}`.toLowerCase().includes(q)),
  });
  setMain(el("h1", {}, t("hubAllRuns")), el("div", { class: "sub" }, t("nRuns", ov.experiments.reduce((s, e) => s + e.runs, 0))), bar, body);
}

function hubDocs(projects, ov) {
  const preOnly = el("input", { type: "checkbox" });
  const preLabel = el("label", { style: "display:inline-flex;gap:5px;align-items:center" }, preOnly, t("preregRegistry"));
  const cols = [
    { label: t("colProject"), val: (d) => d.project_title, cell: (d) => el("a", { href: `${pBase(d.project)}/docs` }, d.project_title) },
    { label: t("navDocs"), val: (d) => d.title,
      cell: (d) => el("a", { href: `${pBase(d.project)}/docs/${d.name.split("/").map(encodeURIComponent).join("/")}` }, d.title) },
    { label: t("colFile"), val: (d) => d.path, cell: (d) => el("span", { class: "mono", style: "color:var(--text-muted)" }, d.path) },
    { label: t("preregRegistry"), val: (d) => +d.is_prereg, cell: (d) => (d.is_prereg ? "✓" : "—") },
    { label: t("colRuns"), val: (d) => d.cited_runs, cell: (d) => d.cited_runs || "—" },
    { label: t("colStatus"), val: (d) => d.cited_runs,
      cell: (d) => el("span", { style: "display:inline-flex;gap:6px" }, ...Object.entries(d.cited_statuses).map(([s, n]) => el("span", {}, statusBadge(s), ` ${n}`))) },
  ];
  const [bar, body] = overviewTable({
    projects, rows: ov.docs, cols, extraFilters: [preLabel],
    match: (d, q) => (!preOnly.checked || d.is_prereg) && (!q || `${d.title} ${d.name} ${d.path} ${d.project_title}`.toLowerCase().includes(q)),
  });
  setMain(el("h1", {}, t("hubAllDocs")), el("div", { class: "sub" }, `${ov.docs.length} · ${ov.docs.filter((d) => d.is_prereg).length} ${t("preregRegistry").toLowerCase()}`), bar, body);
}

async function pageHub(mode, gen) {
  clearTimeout(hubTimer);
  const wide = mode === "experiments" || mode === "docs";
  const [projects, ov] = await Promise.all([api("/api/hub/projects"), wide ? api("/api/hub/overview") : null]);
  if (gen !== state.navGen) return;
  state.hubProjects = projects;
  refreshProjectSwitcher();
  hubSidebar(projects, mode);
  if (mode === "experiments") return hubExperiments(projects, ov);
  if (mode === "docs") return hubDocs(projects, ov);

  const totalRuns = projects.reduce((s, p) => s + p.total_runs, 0);
  const totalLive = projects.reduce((s, p) => s + p.running, 0);
  const onlyActive = mode === "active";

  let saved = {};
  try { saved = JSON.parse(sessionStorage.getItem("evida:hubq")) || {}; } catch {}
  const qIn = el("input", { type: "search", placeholder: t("hubSearch"), value: saved.q || "" });
  const statusSel = el("select", {},
    el("option", { value: "" }, t("allStatuses")),
    ...["ok", "running", "failed", "partial", "incomplete"].map((s) => el("option", { value: s }, t("st_" + s))));
  const verdictSel = el("select", {},
    el("option", { value: "" }, t("allVerdicts")),
    ...VERDICTS.slice().reverse().map((v) => el("option", { value: v }, t("vd_" + v))));
  statusSel.value = saved.st || "";
  verdictSel.value = saved.vd || "";

  // Inline "+ Add project" bar.
  const addBar = el("div", { class: "toolbar", style: "display:none;margin-bottom:14px" });
  const pathIn = el("input", { type: "text", placeholder: t("hubAddPlaceholder"), style: "flex:1;min-width:260px" });
  const addSubmit = el("button", {
    class: "primary",
    onclick: async () => {
      const val = pathIn.value.trim();
      if (!val) return;
      addSubmit.disabled = true;
      try {
        await api("/api/hub/projects", { method: "POST", body: JSON.stringify({ path: val }) });
        pathIn.value = "";
        route();
      } catch (e) {
        showToast(el("div", {}, statusBadge("failed"), " ", `${t("error")}: ${e.message}`), 5000);
      } finally {
        addSubmit.disabled = false;
      }
    },
  }, t("hubAddBtn"));
  pathIn.onkeydown = (e) => { if (e.key === "Enter") addSubmit.click(); };
  addBar.append(pathIn, addSubmit);
  const addBtn = el("button", {
    onclick: () => {
      addBar.style.display = addBar.style.display === "none" ? "flex" : "none";
      if (addBar.style.display === "flex") pathIn.focus();
    },
  }, t("hubAdd"));

  const body = el("div");
  let limit = 60;

  const renderCards = () => {
    const shown = onlyActive ? projects.filter((p) => p.running > 0) : projects;
    body.replaceChildren(
      shown.length
        ? el("div", { class: "hub-grid" }, ...shown.map(projectCard))
        : el("div", { class: "empty" }, t("hubEmpty")),
    );
  };

  const runSearch = async () => {
    const q = qIn.value.trim(), st = statusSel.value, vd = verdictSel.value;
    try { sessionStorage.setItem("evida:hubq", JSON.stringify({ q, st, vd })); } catch {}
    if (!q && !st && !vd) { searchSeq++; return renderCards(); }
    const seq = ++searchSeq;
    let data;
    try {
      data = await api(`/api/hub/search?${qs({ q, status: st, verdict: vd, limit })}`);
    } catch (e) {
      if (seq === searchSeq && gen === state.navGen) body.replaceChildren(el("div", { class: "empty" }, `${t("error")}: ${e.message}`));
      return;
    }
    if (seq !== searchSeq || gen !== state.navGen) return;
    const nodes = [];
    if (data.projects && data.projects.length) {
      nodes.push(el("h2", { style: "margin-top:0" }, `${t("hubProjects")} (${data.projects.length})`),
        el("div", { class: "hub-grid", style: "margin-bottom:16px" }, ...data.projects.map(projectCard)));
    }
    if (data.runs && data.runs.length) {
      const total = data.total_runs ?? data.runs.length;
      nodes.push(
        el("h2", {}, total > data.runs.length ? t("hubHitsRunsOf", data.runs.length, total) : t("hubHitsRuns", data.runs.length)),
        el("div", { class: "card table-wrap" }, el("table", {},
          el("thead", {}, el("tr", {},
            el("th", {}, t("colProject")), el("th", {}, t("colRun")), el("th", {}, t("colExperiment")),
            el("th", {}, t("colStatus")), el("th", {}, t("colVerdict")), el("th", {}, t("summary")), el("th", {}, t("note")))),
          el("tbody", {}, ...data.runs.map((r) => {
            const flat = Object.entries(flatten(r.summary || {})).filter(([, v]) => typeof v === "number").slice(0, 3)
              .map(([k, v]) => `${k}=${fmt(v)}`).join("  ");
            return el("tr", {},
              el("td", {}, el("a", { href: `${pBase(r.project)}/runs`, class: "tag" }, r.project_title)),
              el("td", {}, el("a", { href: `${pBase(r.project)}/run/${encodeURIComponent(r.run_id)}`, class: "mono" }, r.run_id)),
              el("td", {}, r.experiment),
              el("td", {}, statusBadge(r.status)),
              el("td", {}, verdictBadge(r.verdict) || "—"),
              el("td", { class: "mono" }, flat || "—"),
              el("td", { style: "white-space:normal;max-width:260px" }, r.note || ""));
          })))),
        total > data.runs.length && limit < 200
          ? el("button", { style: "margin-top:10px", onclick: () => { limit = Math.min(limit + 60, 200); runSearch(); } }, t("hubLoadMore"))
          : null,
      );
    }
    if (data.docs && data.docs.length) {
      const total = data.total_docs ?? data.docs.length;
      nodes.push(
        el("h2", {}, total > data.docs.length ? t("hubHitsDocsOf", data.docs.length, total) : t("hubHitsDocs", data.docs.length)),
        el("div", { class: "card" }, ...data.docs.map((d) =>
          el("a", {
            class: "doc-hit",
            href: `${pBase(d.project)}/docs/${d.name.split("/").map(encodeURIComponent).join("/")}`,
          },
            el("div", {}, el("span", { class: "tag" }, d.project_title), " ", el("b", {}, d.title), " ",
              el("span", { class: "mono", style: "color:var(--text-muted);font-size:12px" }, d.path)),
            el("div", { class: "doc-hit-snip" }, d.snippet)))),
      );
    }
    body.replaceChildren(...(nodes.length ? nodes : [el("div", { class: "empty" }, t("hubNoHits"))]));
  };

  const queue = () => { limit = 60; clearTimeout(hubTimer); hubTimer = setTimeout(runSearch, 180); };
  qIn.oninput = queue;
  statusSel.onchange = queue;
  verdictSel.onchange = queue;

  setMain(
    el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap" },
      el("div", {},
        el("h1", {}, t("hubTitle")),
        el("div", { class: "sub" }, t("hubSub", projects.length, totalRuns, totalLive))),
      addBtn),
    addBar,
    el("div", { class: "hub-search-bar" }, qIn, statusSel, verdictSel),
    body,
  );
  renderCards();
  if (saved.q || saved.st || saved.vd) runSearch();
}

function refreshProjectSwitcher() {
  const sel = $("#project-switch");
  if (!state.hubMode || !state.projectSlug) { sel.hidden = true; return; }
  sel.hidden = false;
  sel.replaceChildren(
    el("option", { value: "" }, t("hubBack")),
    ...state.hubProjects.map((p) => {
      const o = el("option", { value: p.slug }, p.running ? `● ${p.title}` : p.title);
      o.selected = p.slug === state.projectSlug;
      return o;
    }),
  );
  sel.onchange = () => {
    if (!sel.value) { location.hash = "#/hub"; return; }
    // Stay in the same section; run/compare detail pages map to the runs list.
    const sec = (location.hash.match(/^#\/p\/[^/]+\/([^/?]+)/) || [])[1];
    location.hash = `${pBase(sel.value)}/${["experiments", "runs", "docs", "data"].includes(sec) ? sec : "runs"}`;
  };
}
