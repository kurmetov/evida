"use strict";

// ---------- Compare Runs (scalars + delta + 95% CI + vector/per-class & matrix diff) ----------
const cmpHash = (ids) => routeHref(ids.length ? `compare/${ids.map(encodeURIComponent).join(",")}` : "compare");
const cmpGo = (ids) => {
  state.selected = new Set(ids); saveSel();
  const target = cmpHash(ids);
  if (location.hash === target) route(); else location.hash = target;
};

// Run picker (sidebar and main): filter box, checkbox list, "Compare (N)" button. Selection lives in state.selected.
function runPicker({ compact }) {
  const q = el("input", { type: "search", class: "side-filter", placeholder: t("filterKeys") });
  const list = el("div", compact ? {} : { class: "card scroll" });
  const btn = el("button", { class: "primary" });
  const sync = () => {
    btn.textContent = `${t("navCompare")} (${state.selected.size})`;
    btn.disabled = state.selected.size < 2;
  };
  const render = () => {
    const f = q.value.toLowerCase();
    const rows = state.runs.filter((r) => !f || [r.run_id, r.experiment, r.verdict, r.note].some((x) => String(x ?? "").toLowerCase().includes(f)));
    const box = (r) => {
      const c = el("input", { type: "checkbox" });
      c.checked = state.selected.has(r.run_id);
      c.onchange = () => { c.checked ? state.selected.add(r.run_id) : state.selected.delete(r.run_id); saveSel(); sync(); };
      return c;
    };
    if (compact) {
      list.replaceChildren(...rows.map((r) => el("label", { class: state.selected.has(r.run_id) ? "active" : "", title: `${r.experiment} · ${r.run_id}`, style: "display:flex;gap:6px;align-items:center;padding:3px 0" },
        box(r), el("span", { class: "mono", style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0" }, r.run_id))));
    } else {
      list.replaceChildren(el("table", {},
        el("thead", {}, el("tr", {}, el("th", {}), el("th", {}, "run"), el("th", {}, t("experiments")), el("th", {}, "status"), el("th", {}, "verdict"))),
        el("tbody", {}, ...rows.map((r) => el("tr", {},
          el("td", {}, box(r)),
          el("td", { class: "mono" }, el("a", { href: routeHref(`run/${encodeURIComponent(r.run_id)}`) }, r.run_id)),
          el("td", {}, r.experiment), el("td", {}, statusBadge(r.status)), el("td", {}, verdictBadge(r.verdict))))))
      );
    }
  };
  q.oninput = render; btn.onclick = () => cmpGo([...state.selected]);
  render(); sync();
  return { q, list, btn };
}

async function pageCompare(idList, gen) {
  await loadRuns();
  if (gen !== state.navGen) return;
  const wanted = idList ? idList.split(",") : [...state.selected];
  const ids = wanted.filter((id) => state.runs.some((r) => r.run_id === id));
  state.selected = new Set(ids); saveSel(); // C4: URL is the source of truth for the selection

  const sp = runPicker({ compact: true });
  setSide(el("h4", {}, t("navCompare")), el("a", { href: routeHref("runs") }, "← ", t("navRuns")), sp.q, sp.btn, sp.list);

  if (ids.length < 2) {
    const mp = runPicker({ compact: false });
    return setMain(el("h1", {}, t("navCompare")), el("div", { class: "sub" }, t("pickRuns")),
      el("div", { class: "toolbar" }, mp.q, mp.btn), mp.list);
  }
  const data = await api(`/api/compare?ids=${encodeURIComponent(ids.join(","))}`);
  if (gen !== state.navGen) return;
  const runs = data.runs;
  const nCols = runs.length + 1;

  const onlyDiff = el("input", { type: "checkbox", id: "od" });
  onlyDiff.checked = true;
  const keyQ = el("input", { type: "search", placeholder: t("filterKeys") });
  const count = el("span", { class: "sub", style: "margin:0" });
  const tbody = el("tbody");
  const GROUPS = ["summary", "config", "tags", "meta"];
  const groupOf = (k) => { const p = k.split(".")[0]; return GROUPS.includes(p) ? p : "other"; };
  const groupName = (g) => g === "other" ? "…" : t("group" + g[0].toUpperCase() + g.slice(1));
  const cell = (v, i, row) => {
    const s = fmt(v);
    const long = s.length > 200;
    return el("td", { class: "mono" + (row.changed ? " changed" : ""), title: long ? s : null },
      long ? s.slice(0, 200) + "…" : s, i > 0 ? fmtDelta(row.deltas[i], row.key) : null);
  };
  const render = () => {
    const f = keyQ.value.toLowerCase();
    const shown = data.scalars.filter((row) => (!onlyDiff.checked || row.changed) && row.key.toLowerCase().includes(f));
    count.textContent = t("showingKeys", shown.length, data.scalars.length);
    if (!shown.length) {
      return tbody.replaceChildren(el("tr", {}, el("td", { colspan: nCols, class: "empty" }, onlyDiff.checked ? t("noDiffs") : t("noMatch"))));
    }
    const nodes = [];
    for (const g of [...GROUPS, "other"]) {
      const rows = shown.filter((r) => groupOf(r.key) === g);
      if (!rows.length) continue;
      nodes.push(el("tr", { class: "group-row" }, el("th", { colspan: nCols }, groupName(g))));
      for (const row of rows) nodes.push(el("tr", {}, el("td", { class: "mono" }, row.key), ...row.values.map((v, i) => cell(v, i, row))));
    }
    tbody.replaceChildren(...nodes);
  };
  onlyDiff.onchange = render; keyQ.oninput = render; render();

  // C2: run management in the column headers.
  const move = (i, j) => { const a = [...ids]; [a[i], a[j]] = [a[j], a[i]]; cmpGo(a); };
  const mini = (label, title, fn) => el("button", { class: "btn-sm", title, onclick: fn }, label);
  const runTh = (r, i) => el("th", {},
    el("a", { href: routeHref(`run/${encodeURIComponent(r.run_id)}`), class: "mono" }, r.run_id),
    i === 0 ? el("span", { class: "tag", style: "margin-left:6px" }, t("base")) : null,
    " ", verdictBadge(r.verdict),
    el("div", { style: "margin-top:4px;display:flex;gap:4px" },
      i > 0 ? mini("★", t("makeBase"), () => cmpGo([ids[i], ...ids.filter((_, k) => k !== i)])) : null,
      ids.length > 2 && i > 0 ? mini("←", "←", () => move(i, i - 1)) : null,
      ids.length > 2 && i < ids.length - 1 ? mini("→", "→", () => move(i, i + 1)) : null,
      mini("×", t("removeRun"), () => cmpGo(ids.filter((_, k) => k !== i)))));

  // 95% CI table (per-seed / per-fold comparison between run[0] and run[1]).
  const ciEntries = Object.entries(data.ci95 || {});
  const ciBox = ciEntries.length
    ? el("div", {},
        el("h2", {}, `${t("ciTitle")}: ${runs[0].run_id} vs ${runs[1].run_id}`),
        el("div", { class: "card scroll" }, el("table", {},
          el("thead", {}, el("tr", {}, el("th", {}, t("key")), el("th", { class: "num" }, "Δ"), el("th", { class: "num" }, "± 95% CI"), el("th", {}, t("ciMode")))),
          el("tbody", {}, ...ciEntries.map(([mk, ci]) => el("tr", {},
            el("td", { class: "mono" }, mk),
            el("td", { class: "num mono" }, fmtDelta(ci.delta, mk)),
            el("td", { class: "num mono" }, `± ${fmt(ci.ci95)}`),
            el("td", {}, ci.paired ? t("ciPaired", ci.n) : t("ciUnpaired", ci.n_a, ci.n_b))))))))
    : null;

  // Vector / per-class / confusion matrix diffs.
  const vecNodes = [];
  if (data.vectors && data.vectors.length) {
    vecNodes.push(el("h2", {}, t("vectorsTitle")));
    for (const vec of data.vectors) {
      if (vec.kind === "map" || vec.kind === "vector") {
        vecNodes.push(el("div", { class: "card pad", style: "margin-bottom:14px" },
          el("div", { style: "font-weight:600;margin-bottom:8px", class: "mono" }, vec.key),
          el("div", { class: "scroll" }, el("table", {},
            el("thead", {}, el("tr", {},
              el("th", {}, t("key")),
              ...runs.map((r, i) => el("th", { class: "num mono" }, i === 0 ? `${r.run_id} (A)` : r.run_id)))),
            el("tbody", {}, ...vec.rows.map((r) => el("tr", {},
              el("td", { class: "mono" }, r.label),
              ...r.values.map((v, i) => el("td", { class: "num mono" }, fmt(v), i > 0 ? fmtDelta(r.deltas[i]) : null)))))))));
      } else if (vec.kind === "matrix" && vec.diff && vec.diff.length && vec.diff[0] && vec.diff[0].length) {
        const maxAbs = Math.max(...vec.diff.flat().map((x) => Math.abs(x)), 1e-9);
        const cellStyle = (d) => {
          if (!d) return "";
          const pct = Math.round(Math.min(45, 8 + 37 * Math.abs(d) / maxAbs));
          return `background:color-mix(in srgb, var(${d > 0 ? "--good" : "--critical"}) ${pct}%, transparent)`;
        };
        vecNodes.push(el("div", { class: "card pad", style: "margin-bottom:14px" },
          el("div", { style: "font-weight:600;margin-bottom:4px", class: "mono" }, `${vec.key} (B − A)`),
          el("div", { class: "sub", style: "margin:0 0 8px" }, t("matrixHint")),
          el("div", { class: "scroll" }, el("table", {},
            el("thead", {}, el("tr", {}, el("th", {}, "#"), ...vec.diff[0].map((_, j) => el("th", { class: "num mono" }, String(j))))),
            el("tbody", {}, ...vec.diff.map((row, i) => el("tr", {},
              el("th", { class: "mono" }, String(i)),
              ...row.map((d) => el("td", { class: "num mono", style: cellStyle(d) }, d > 0 ? `+${fmt(d)}` : fmt(d))))))))));
      }
    }
  }

  setMain(
    el("h1", {}, t("navCompare")),
    el("div", { class: "toolbar" }, onlyDiff, el("label", { for: "od" }, t("onlyDiff")), keyQ, count,
      el("button", { onclick: () => cmpGo([]) }, t("resetSel"))),
    el("div", { class: "card scroll diff" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, t("key")), ...runs.map(runTh))),
      tbody)),
    ciBox,
    ...vecNodes,
  );
}
