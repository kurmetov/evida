"use strict";

// ---------- Multi-project Research Hub home screen ----------
function projectCard(c) {
  const live = c.running > 0 ? el("span", { class: "live-pill" }, `● ${c.running} ${t("st_running")}`) : null;
  const bestBox = c.primary_metric && c.best_value != null
    ? el("div", { class: "hub-card-metric" },
        el("span", { class: "mono", style: "color:var(--text-secondary)" }, c.primary_metric),
        el("b", { class: "mono" }, fmt(c.best_value)))
    : null;
  const verdictPills = Object.entries(c.verdicts || {}).map(([k, n]) =>
    el("span", { class: `verdict verdict-${["accepted", "rejected", "closed", "shipped"].includes(k) ? k : "closed"}` }, `${n} ${t("vd_" + k)}`));
  const expTags = (c.experiments || []).slice(0, 4).map((e) => el("span", { class: "tag" }, e));
  const stats = [
    `${c.total_runs} runs`,
    c.ok ? `${c.ok} ok` : null,
    c.failed ? `${c.failed} failed` : null,
    c.incomplete ? `${c.incomplete} incomplete` : null,
  ].filter(Boolean).join(" · ");

  return el("a", { class: "hub-card", href: `#/p/${encodeURIComponent(c.slug)}/runs` },
    el("div", { class: "hub-card-head" }, el("span", { class: "hub-card-title" }, c.title), live),
    el("div", { class: "hub-card-path mono", title: c.path }, c.path),
    bestBox,
    (verdictPills.length || expTags.length) ? el("div", { class: "toolbar", style: "margin:0;gap:5px" }, ...verdictPills, ...expTags) : null,
    el("div", { class: "hub-card-foot" },
      el("span", {}, stats),
      el("span", {}, c.last_activity ? c.last_activity.replace("T", " ").slice(0, 16) : "—")),
  );
}

async function pageHub(filterMode, gen) {
  const projects = await api("/api/hub/projects");
  if (gen !== state.navGen) return;
  state.hubProjects = projects;
  refreshProjectSwitcher();

  const totalRuns = projects.reduce((s, p) => s + p.total_runs, 0);
  const totalLive = projects.reduce((s, p) => s + p.running, 0);
  const onlyActive = filterMode === "active";

  setSide(
    el("h4", {}, t("hubTitle")),
    el("a", { href: "#/hub", class: !onlyActive ? "active" : "" }, el("span", {}, t("hubAll")), el("span", { class: "count" }, projects.length)),
    el("a", { href: "#/hub/active", class: onlyActive ? "active" : "" }, el("span", {}, t("hubActive")), el("span", { class: "count" }, projects.filter((p) => p.running > 0).length)),
    el("h4", {}, t("hubProjects")),
    ...projects.map((p) => el("a", { href: `#/p/${encodeURIComponent(p.slug)}/runs`, title: p.path },
      el("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, p.title),
      el("span", { class: "count" }, p.running ? `● ${p.running}` : p.total_runs))),
  );

  const qIn = el("input", { type: "search", placeholder: t("hubSearch") });
  const statusSel = el("select", {},
    el("option", { value: "" }, t("allStatuses")),
    ...["ok", "running", "failed", "partial", "incomplete"].map((s) => el("option", { value: s }, t("st_" + s))));
  const verdictSel = el("select", {},
    el("option", { value: "" }, t("allVerdicts")),
    ...["accepted", "shipped", "rejected", "closed"].map((v) => el("option", { value: v }, t("vd_" + v))));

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
  let timer = null;

  const renderCards = () => {
    const shown = onlyActive ? projects.filter((p) => p.running > 0) : projects;
    body.replaceChildren(
      shown.length
        ? el("div", { class: "hub-grid" }, ...shown.map(projectCard))
        : el("div", { class: "empty" }, t("hubEmpty")),
    );
  };

  const runSearch = async () => {
    const q = qIn.value.trim();
    const st = statusSel.value;
    const vd = verdictSel.value;
    if (!q && !st && !vd) return renderCards();
    const data = await api(`/api/hub/search?${qs({ q, status: st, verdict: vd, limit: 60 })}`);
    if (gen !== state.navGen) return;
    const nodes = [];
    if (data.projects && data.projects.length) {
      nodes.push(el("h2", { style: "margin-top:0" }, `${t("hubProjects")} (${data.projects.length})`),
        el("div", { class: "hub-grid", style: "margin-bottom:16px" }, ...data.projects.map(projectCard)));
    }
    if (data.runs && data.runs.length) {
      nodes.push(
        el("h2", {}, t("hubHitsRuns", data.runs.length)),
        el("div", { class: "card scroll" }, el("table", {},
          el("thead", {}, el("tr", {},
            el("th", {}, t("colProject")), el("th", {}, t("colRun")), el("th", {}, t("colExperiment")),
            el("th", {}, t("colStatus")), el("th", {}, t("colVerdict")), el("th", {}, t("summary")), el("th", {}, t("note")))),
          el("tbody", {}, ...data.runs.map((r) => {
            const flat = Object.entries(flatten(r.summary || {})).filter(([, v]) => typeof v === "number").slice(0, 3)
              .map(([k, v]) => `${k}=${fmt(v)}`).join("  ");
            return el("tr", {},
              el("td", {}, el("a", { href: `#/p/${encodeURIComponent(r.project)}/runs`, class: "tag" }, r.project_title)),
              el("td", {}, el("a", { href: `#/p/${encodeURIComponent(r.project)}/run/${encodeURIComponent(r.run_id)}`, class: "mono" }, r.run_id)),
              el("td", {}, r.experiment),
              el("td", {}, statusBadge(r.status)),
              el("td", {}, verdictBadge(r.verdict) || "—"),
              el("td", { class: "mono" }, flat || "—"),
              el("td", { style: "white-space:normal;max-width:260px" }, r.note || ""));
          })))),
      );
    }
    if (data.docs && data.docs.length) {
      nodes.push(
        el("h2", {}, t("hubHitsDocs", data.docs.length)),
        el("div", { class: "card" }, ...data.docs.map((d) =>
          el("a", {
            class: "doc-hit",
            href: `#/p/${encodeURIComponent(d.project)}/docs/${d.name.split("/").map(encodeURIComponent).join("/")}`,
          },
            el("div", {}, el("span", { class: "tag" }, d.project_title), " ", el("b", {}, d.title), " ",
              el("span", { class: "mono", style: "color:var(--text-muted);font-size:12px" }, d.path)),
            el("div", { class: "doc-hit-snip" }, d.snippet)))),
      );
    }
    body.replaceChildren(...(nodes.length ? nodes : [el("div", { class: "empty" }, t("hubNoHits"))]));
  };

  qIn.oninput = () => { clearTimeout(timer); timer = setTimeout(runSearch, 180); };
  statusSel.onchange = runSearch;
  verdictSel.onchange = runSearch;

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
    location.hash = sel.value ? `#/p/${encodeURIComponent(sel.value)}/runs` : "#/hub";
  };
}
