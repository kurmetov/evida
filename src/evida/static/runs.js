"use strict";

function sideExperiments(active) {
  const counts = {};
  for (const r of state.runs) counts[r.experiment] = (counts[r.experiment] || 0) + 1;
  const link = (name, label, n) => el("a", {
    href: name ? routeHref(`runs/${encodeURIComponent(name)}`) : routeHref("runs"),
    class: active === name ? "active" : "",
  }, el("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, label), el("span", { class: "count" }, n));
  setSide(
    el("h4", {}, t("experiments")),
    link(undefined, t("allRuns"), state.runs.length),
    ...Object.keys(counts).sort(cmp).map((k) => link(k, k, counts[k])),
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
  sideExperiments(exp);
  const baseRuns = state.runs.filter((r) => !exp || r.experiment === exp);
  const metricCols = pickSummaryCols(baseRuns);
  const flatById = new Map(baseRuns.map((r) => [r.run_id, flatten(r.summary || {})]));

  const q = el("input", { type: "search", placeholder: t("filterRuns"), style: "width:220px" });
  const statusSel = el("select", {},
    el("option", { value: "" }, t("allStatuses")),
    ...["ok", "running", "failed", "partial", "incomplete"].map((s) => el("option", { value: s }, t("st_" + s))));
  const verdictSel = el("select", {},
    el("option", { value: "" }, t("allVerdicts")),
    ...["accepted", "shipped", "rejected", "closed"].map((v) => el("option", { value: v }, t("vd_" + v))),
    el("option", { value: "none" }, t("noVerdict")));
  const cmpBtn = el("button", { class: "primary", onclick: () => (location.hash = routeHref(`compare/${[...state.selected].join(",")}`)) });
  const thead = el("thead");
  const tbody = el("tbody");
  let sortKey = "started_at", sortAsc = false;

  const updateBtn = () => { cmpBtn.textContent = t("compareN", state.selected.size); cmpBtn.disabled = state.selected.size < 2; };

  const getVal = (r, key) => {
    if (key.startsWith("m:")) return flatById.get(r.run_id)?.[key.slice(2)] ?? null;
    return r[key] ?? null;
  };

  const cols = [
    { key: null, label: "" },
    { key: "run_id", label: t("colRun") },
    { key: "experiment", label: t("colExperiment") },
    { key: null, label: t("colTags") },
    { key: "status", label: t("colStatus") },
    { key: "verdict", label: t("colVerdict") },
    ...metricCols.map((m) => ({ key: `m:${m}`, label: m, num: true })),
    { key: null, label: "Git" },
    { key: "started_at", label: t("colStarted") },
    { key: "elapsed_s", label: t("colDuration"), num: true },
  ];

  const renderHead = () => {
    thead.replaceChildren(el("tr", {}, ...cols.map((c) => {
      if (!c.key) return el("th", { class: c.num ? "num" : "" }, c.label);
      const arrow = sortKey === c.key ? (sortAsc ? " ▲" : " ▼") : "";
      return el("th", {
        class: "sortable" + (c.num ? " num" : ""),
        onclick: () => {
          if (sortKey === c.key) sortAsc = !sortAsc;
          else { sortKey = c.key; sortAsc = !c.num && c.key !== "started_at"; }
          renderHead(); renderBody();
        },
      }, c.label + arrow);
    })));
  };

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
    tbody.replaceChildren(...sorted.map((r) => {
      const cb = el("input", { type: "checkbox", "aria-label": `select ${r.run_id}` });
      cb.checked = state.selected.has(r.run_id);
      cb.onchange = () => { cb.checked ? state.selected.add(r.run_id) : state.selected.delete(r.run_id); saveSel(); updateBtn(); };
      const flat = flatById.get(r.run_id) || {};
      const delta = r.delta || {};
      return el("tr", {},
        el("td", {}, cb),
        el("td", {}, el("a", { href: routeHref(`run/${encodeURIComponent(r.run_id)}`), class: "mono" }, r.run_id)),
        el("td", {}, r.experiment),
        el("td", {}, ...Object.entries(r.tags || {}).map(([k, v]) => el("span", { class: "tag" }, `${k}: ${v}`))),
        el("td", {}, statusBadge(r.status)),
        el("td", {}, verdictBadge(r.verdict) || el("span", { style: "color:var(--text-muted)" }, "—")),
        ...metricCols.map((m) => el("td", { class: "num mono" }, fmt(flat[m]), fmtDelta(delta[m]))),
        el("td", { class: "mono", title: r.git_commit || "" }, (r.git_commit || "").slice(0, 7) || "—", r.git_dirty ? el("span", { class: "tag", style: "margin-left:6px" }, "dirty") : ""),
        el("td", { title: r.started_at || "" }, (r.started_at || "").replace("T", " ").slice(0, 16)),
        el("td", { class: "num" }, dur(r.elapsed_s)));
    }));
  };

  q.oninput = renderBody;
  statusSel.onchange = renderBody;
  verdictSel.onchange = renderBody;
  renderHead(); renderBody(); updateBtn();
  setMain(
    el("h1", {}, exp || t("allRuns")),
    el("div", { class: "sub" }, t("runsSub", baseRuns.length, CFG.runs_rel || CFG.runs)),
    el("div", { class: "toolbar" }, q, statusSel, verdictSel, cmpBtn),
    el("div", { class: "card scroll" }, el("table", {}, thead, tbody)),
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
  const liveCtrl = run.status === "running"
    ? (() => {
        const btn = el("button", { style: "padding:2px 8px;font-size:12px" }, t("pauseLive"));
        btn.onclick = () => { livePaused = !livePaused; btn.textContent = livePaused ? t("resumeLive") : t("pauseLive"); };
        return el("span", { class: "live-pill" }, `● ${t("liveUpdating")}`, btn);
      })()
    : null;
  const closeBtn = run.status === "incomplete"
    ? el("button", {
        onclick: async () => {
          await api(`/api/run/${encodeURIComponent(id)}/close`, { method: "POST", body: JSON.stringify({ status: "partial" }) });
          showToast(t("saved"));
          route();
        },
      }, t("closeRun"))
    : null;

  setMain(
    el("div", { class: "sub" }, el("a", { href: routeHref(`runs/${encodeURIComponent(run.meta.experiment)}`) }, run.meta.experiment), ` / ${t("run")}`),
    el("h1", { class: "mono" }, run.run_id),
    el("div", { class: "toolbar" },
      statusBadge(run.status),
      verdictBadge(run.meta.verdict),
      liveCtrl,
      closeBtn,
      ...Object.entries(run.meta.tags || {}).map(([k, v]) => el("span", { class: "tag" }, `${k}: ${v}`))),
    el("div", { class: "tabs" }, ...tabs.map((tb) => el("a", {
      href: routeHref(`run/${encodeURIComponent(id)}/${tb}`), class: tb === tab ? "active" : "",
    }, t("tab_" + tb)))),
    body,
  );
  const isLive = () => run.status === "running" && !livePaused;
  if (tab === "overview") return tabOverview(run, body, gen, isLive);
  if (tab === "parameters") return tabParams(run, body);
  if (tab === "metrics") return tabMetrics(run, body, gen, isLive);
  if (tab === "log") return tabLog(run, body, gen, isLive);
  if (tab === "reports") return tabReports(run, body);
  if (tab === "files") return tabFiles(run, body);
}

function tabOverview(run, body, gen, isLive) {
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
  const baseSel = el("select", { style: "max-width:220px" },
    el("option", { value: "" }, "—"),
    ...state.runs.filter((r) => r.run_id !== run.run_id).slice(0, 100).map((r) => {
      const o = el("option", { value: r.run_id }, r.run_id);
      o.selected = m.baseline === r.run_id;
      return o;
    }));
  const noteIn = el("input", { type: "text", value: m.note || "", placeholder: t("note"), style: "min-width:180px;flex:1" });
  const saveBtn = el("button", {
    class: "primary",
    onclick: async () => {
      saveBtn.disabled = true;
      await api(`/api/run/${encodeURIComponent(run.run_id)}/verdict`, {
        method: "POST",
        body: JSON.stringify({ verdict: vdSel.value || null, baseline: baseSel.value || null, note: noteIn.value }),
      });
      saveBtn.disabled = false;
      showToast(t("saved"));
      route();
    },
  }, t("save"));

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
        ? kv(shown.map(([k, v]) => [k, el("span", { class: "mono" }, fmt(v), fmtDelta(delta[k]))]))
        : el("div", { class: "empty" }, t("noSummary")),
      more,
    ]));
  };
  renderSummary(40);

  body.append(
    el("div", { class: "card pad", style: "margin-bottom:14px" },
      el("div", { class: "toolbar", style: "margin:0" },
        el("label", {}, `${t("colVerdict")}: `, vdSel),
        el("label", {}, `${t("baseline")}: `, baseSel),
        noteIn, saveBtn)),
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
      sumCard));
  const pr = run.preregistration;
  body.append(
    el("h2", {}, pr ? `${t("prereg")} (${pr.file})` : t("prereg")),
    el("div", { class: "card pad" }, pr ? md(pr.text) : el("div", { class: "empty" }, t("noPrereg"))),
  );

  if (run.status === "running") {
    setLivePoll(async () => {
      if (!isLive() || gen !== state.navGen) return;
      try {
        const fresh = await api(`/api/run/${encodeURIComponent(run.run_id)}`);
        if (gen !== state.navGen) return;
        if (fresh.status !== "running") { clearLivePoll(); route(); }
      } catch {}
    }, 3000);
  }
}

function tabParams(run, body) {
  const flat = flatten(run.config);
  const q = el("input", { type: "search", placeholder: t("filterParams"), style: "width:260px" });
  const tbody = el("tbody");
  const render = () => {
    const f = q.value.toLowerCase();
    tbody.replaceChildren(...Object.entries(flat).filter(([k]) => k.toLowerCase().includes(f))
      .map(([k, v]) => el("tr", {}, el("td", { class: "mono" }, k), el("td", { class: "mono" }, fmt(v)))));
  };
  q.oninput = render; render();
  body.append(
    el("div", { class: "toolbar" }, q, el("span", { class: "sub", style: "margin:0" }, t("nParams", Object.keys(flat).length))),
    el("div", { class: "card scroll" }, el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, t("parameter")), el("th", {}, t("value")))), tbody)),
  );
}

// Metrics: rows from metrics.jsonl -> filters, pivot heatmap (last/max/min), step curves, raw table + live polling.
async function tabMetrics(run, body, gen, isLive) {
  let rows = await api(`/api/run/${encodeURIComponent(run.run_id)}/metrics`);
  if (gen !== state.navGen) return;
  const rootBox = el("div");
  body.append(rootBox);

  let st = null;
  function rebuild() {
    if (!rows.length) return rootBox.replaceChildren(el("div", { class: "empty" }, t("noMetrics")));
    const cols = [...new Set(rows.flatMap(Object.keys))].filter((c) => c !== "_t");
    const uniq = (c) => [...new Set(rows.map((r) => r[c]).filter((v) => v !== undefined))];
    const isNum = (c) => rows.every((r) => r[c] === undefined || typeof r[c] === "number");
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
        filters: {},
      };
    } else {
      st.value = pick(st.value, metrics, metrics[0]);
      st.col = pick(st.col, dims, dims[0]);
      st.rows = st.rows.filter((d) => dims.includes(d) && d !== st.col);
    }
    const persist = () => sset(key, { col: st.col, rows: st.rows, value: st.value, agg: st.agg });

    const filterBox = el("div", { class: "controls" });
    for (const d of dims) {
      const vals = uniq(d).sort(cmp);
      if (!st.filters[d]) st.filters[d] = new Set(vals.map(String));
      else for (const v of vals) if (!st.filters[d].has(String(v)) && st.filters[d].size === 0) st.filters[d].add(String(v));
      filterBox.append(el("label", {}, d, el("div", { class: "chips" }, ...vals.map((v) => {
        const on = st.filters[d].has(String(v));
        const c = el("span", { class: "chip" + (on ? " on" : ""), role: "switch", tabindex: "0", "aria-checked": String(on) }, fmt(v));
        const toggle = () => {
          const s = st.filters[d], k = String(v);
          s.has(k) ? s.delete(k) : s.add(k);
          c.classList.toggle("on", s.has(k)); c.setAttribute("aria-checked", String(s.has(k))); draw();
        };
        c.onclick = toggle;
        c.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); } };
        return c;
      }))));
    }
    const filtered = () => rows.filter((r) => dims.every((d) => r[d] === undefined || st.filters[d].has(String(r[d]))));

    const sel = (opts, val, onch, multiple, labelFn = (o) => o) => {
      const s = el("select", multiple ? { multiple: true, size: Math.min(opts.length, 5) } : {},
        ...opts.map((o) => { const op = el("option", { value: o }, labelFn(o)); op.selected = multiple ? val.includes(o) : o === val; return op; }));
      s.onchange = () => onch(multiple ? [...s.selectedOptions].map((o) => o.value) : s.value);
      return s;
    };
    const pivotBox = el("div"), chartBox = el("div"), tableBox = el("div");
    const controls = el("div", { class: "controls" },
      el("label", {}, t("value"), sel(metrics, st.value, (v) => { st.value = v; persist(); draw(); })),
      dims.length ? el("label", {}, t("columns"), sel(dims, st.col, (v) => { st.col = v; st.rows = st.rows.filter((r) => r !== v); persist(); draw(); })) : null,
      dims.length ? el("label", {}, t("rowsMulti"), sel(dims, st.rows, (v) => { st.rows = v.filter((x) => x !== st.col); persist(); draw(); }, true)) : null,
      stepKey ? el("label", {}, t("stepAgg"), sel(["last", "max", "min"], st.agg, (v) => { st.agg = v; persist(); draw(); }, false, (o) => t("agg_" + o))) : null);

    function pivotRows(data) {
      const withVal = data.filter((r) => typeof r[st.value] === "number");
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
        if (typeof r[st.value] !== "number") continue;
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
            const s = stats(xs), col = rampColor(hi > lo ? (s.m - lo) / (hi - lo) : 0.5);
            const td = el("td", { class: "heat", tabindex: "0", style: `background:${col.bg};color:${col.fg}` }, s.m.toFixed(3));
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
        el("div", { class: "legend-ramp" }, el("span", {}, fmt(lo)), el("span", { class: "bar", style: `background:linear-gradient(90deg,${c0},${c1})` }), el("span", {}, fmt(hi)),
          el("span", {}, t("hoverHint"))),
      );
    }

    function drawChart(data) {
      if (!stepKey || !st.value) return chartBox.replaceChildren();
      const series = new Map(), labels = new Map();
      for (const r of data) {
        if (typeof r[st.value] !== "number" || typeof r[stepKey] !== "number") continue;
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
      const sx = (x) => L + (x1 > x0 ? (x - x0) / (x1 - x0) : 0.5) * (W - L - R);
      const sy = (y) => T + (1 - (y1 > y0 ? (y - y0) / (y1 - y0) : 0.5)) * (H - T - B);
      const NS = "http://www.w3.org/2000/svg";
      const s = (tag, attrs) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${st.value} vs ${stepKey}` });
      const grid = s("g", { class: "grid" }), axis = s("g", { class: "axis" });
      for (let i = 0; i <= 4; i++) {
        const v = y0 + (y1 - y0) * i / 4, y = sy(v);
        grid.append(s("line", { x1: L, x2: W - R, y1: y, y2: y }));
        const tx = s("text", { x: L - 6, y: y + 4, "text-anchor": "end" }); tx.textContent = fmt(v); axis.append(tx);
      }
      for (let i = 0; i <= 4; i++) {
        const v = x0 + (x1 - x0) * i / 4; const tx = s("text", { x: sx(v), y: H - 8, "text-anchor": "middle" });
        tx.textContent = fmt(Math.round(v)); axis.append(tx);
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
      chartBox.replaceChildren(el("h2", {}, t("byStep", st.value, stepKey)), el("div", { class: "card pad chart" }, svg,
        names.length > 1 ? el("div", { class: "legend" }, ...names.map((n, i) => el("span", {}, el("i", { style: `background:var(--series-${i + 1})` }), labels.get(n)))) : null,
        series.size > 8 ? el("div", { class: "sub" }, t("firstSeries", series.size)) : null));
    }

    function drawTable(data) {
      let sortCol = null, asc = true;
      const box = el("div", { class: "card scroll" });
      const render = () => {
        const d = sortCol ? [...data].sort((a, b) => cmp(a[sortCol], b[sortCol]) * (asc ? 1 : -1)) : data;
        box.replaceChildren(el("table", {},
          el("thead", {}, el("tr", {}, ...cols.map((c) => el("th", {
            class: "sortable" + (metrics.includes(c) ? " num" : ""),
            onclick: () => { asc = sortCol === c ? !asc : true; sortCol = c; render(); },
          }, c + (sortCol === c ? (asc ? " ▲" : " ▼") : ""))))),
          el("tbody", {}, ...d.slice(0, 2000).map((r) => el("tr", {}, ...cols.map((c) =>
            el("td", { class: metrics.includes(c) ? "num" : "mono" }, fmt(r[c]))))))));
      };
      render();
      tableBox.replaceChildren(el("h2", {}, t("rowsTitle", data.length)), box);
    }

    function draw() { const d = filtered(); drawPivot(d); drawChart(d); drawTable(d); }
    rootBox.replaceChildren(el("div", { class: "card pad" }, filterBox, controls), pivotBox, chartBox, tableBox);
    draw();
  }

  rebuild();
  if (run.status === "running") {
    setLivePoll(async () => {
      if (!isLive() || gen !== state.navGen) return;
      try {
        const inc = await api(`/api/run/${encodeURIComponent(run.run_id)}/metrics?offset=${rows.length}`);
        if (gen !== state.navGen) return;
        if (inc.rows && inc.rows.length) {
          rows = rows.concat(inc.rows);
          rebuild();
        }
      } catch {}
    }, 3000);
  }
}

async function tabLog(run, body, gen, isLive) {
  const autoScroll = el("input", { type: "checkbox", id: "log-as" });
  autoScroll.checked = true;
  const pre = el("pre", { class: "raw", style: "max-height:72vh" });
  const wrap = el("div", { class: "card" }, pre);
  body.append(el("div", { class: "toolbar" }, autoScroll, el("label", { for: "log-as" }, t("autoScroll"))), wrap);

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
    if (offset == null) pre.textContent = (r.truncated ? "… (truncated) …\n" : "") + r.text;
    else if (r.text) pre.textContent += r.text;
    offset = r.offset;
    if (autoScroll.checked) pre.scrollTop = pre.scrollHeight;
  };
  await pull();
  if (run.status === "running") {
    setLivePoll(async () => {
      if (!isLive() || gen !== state.navGen) return;
      try { await pull(); } catch {}
    }, 2000);
  }
}

function tabReports(run, body) {
  const names = Object.keys(run.reports);
  if (!names.length) return body.append(el("div", { class: "empty" }, t("noReports")));
  for (const n of names) body.append(el("h2", {}, n), el("div", { class: "card pad" }, md(run.reports[n])));
}

function tabFiles(run, body) {
  const view = el("div");
  const open = async (f) => {
    const r = await api(`/api/run/${encodeURIComponent(run.run_id)}/file/${f.split("/").map(encodeURIComponent).join("/")}`).catch(() => null);
    view.replaceChildren(el("h2", {}, f), el("div", { class: "card" }, r ? el("pre", { class: "raw" }, r.text)
      : el("div", { class: "empty" }, t("binaryFile"))));
  };
  const baseRel = run.dir_rel || (CFG.runs_rel ? `${CFG.runs_rel}/${run.run_id}` : null);
  const dataLink = (f) => DATA_RE.test(f) && baseRel
    ? el("a", { href: routeHref(`data/${encodeURIComponent(`${baseRel}/${f}`)}`), class: "tag" }, t("openInData"))
    : null;
  body.append(el("div", { class: "card" }, el("table", {}, el("tbody", {}, ...run.files.map((f) =>
    el("tr", {}, el("td", {}, el("a", { href: "javascript:void 0", class: "mono", onclick: () => open(f) }, f), " ", dataLink(f))))))), view);
}
