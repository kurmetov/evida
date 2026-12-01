"use strict";

// ---------- Compare Runs (scalars + delta + 95% CI + vector/per-class & matrix diff) ----------
async function pageCompare(idList, gen) {
  await loadRuns();
  if (gen !== state.navGen) return;
  sideExperiments(null);
  const wanted = idList ? idList.split(",") : [...state.selected];
  const ids = wanted.filter((id) => state.runs.some((r) => r.run_id === id));
  if (ids.length < 2) {
    return setMain(el("h1", {}, t("navCompare")), el("div", { class: "empty" }, t("selectTwo")));
  }
  const data = await api(`/api/compare?ids=${encodeURIComponent(ids.join(","))}`);
  if (gen !== state.navGen) return;
  const runs = data.runs;
  const onlyDiff = el("input", { type: "checkbox", id: "od" });
  onlyDiff.checked = true;
  const tbody = el("tbody");
  const render = () => tbody.replaceChildren(...data.scalars
    .filter((row) => !onlyDiff.checked || row.changed)
    .map((row) => el("tr", {},
      el("td", { class: "mono" }, row.key),
      ...row.values.map((v, i) => el("td", { class: "mono" + (row.changed ? " changed" : "") },
        fmt(v), i > 0 ? fmtDelta(row.deltas[i]) : null)))));
  onlyDiff.onchange = render; render();

  // 95% CI table (per-seed / per-fold comparison between run[0] and run[1]).
  const ciEntries = Object.entries(data.ci95 || {});
  const ciBox = ciEntries.length
    ? el("div", {},
        el("h2", {}, t("ciTitle")),
        el("div", { class: "card scroll" }, el("table", {},
          el("thead", {}, el("tr", {}, el("th", {}, t("key")), el("th", { class: "num" }, "Δ"), el("th", { class: "num" }, "± 95% CI"), el("th", {}, "Mode"))),
          el("tbody", {}, ...ciEntries.map(([mk, ci]) => el("tr", {},
            el("td", { class: "mono" }, mk),
            el("td", { class: "num mono" }, fmtDelta(ci.delta)),
            el("td", { class: "num mono" }, `± ${fmt(ci.ci95)}`),
            el("td", {}, ci.paired ? `paired (n=${ci.n})` : `unpaired (${ci.n_a} vs ${ci.n_b})`)))))))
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
      } else if (vec.kind === "matrix" && vec.diff) {
        const maxAbs = Math.max(...vec.diff.flat().map((x) => Math.abs(x)), 1e-9);
        const cellStyle = (d) => {
          if (d === 0) return "";
          const alpha = Math.min(0.45, 0.08 + 0.37 * Math.abs(d) / maxAbs).toFixed(2);
          return d > 0 ? `background:rgba(12,163,12,${alpha})` : `background:rgba(208,59,59,${alpha})`;
        };
        vecNodes.push(el("div", { class: "card pad", style: "margin-bottom:14px" },
          el("div", { style: "font-weight:600;margin-bottom:8px", class: "mono" }, `${vec.key} (B − A)`),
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
    el("div", { class: "toolbar" }, onlyDiff, el("label", { for: "od" }, t("onlyDiff")),
      el("button", {
        onclick: () => {
          state.selected.clear(); saveSel();
          const target = routeHref("compare");
          if (location.hash === target) route(); else location.hash = target;
        },
      }, t("resetSel"))),
    el("div", { class: "card scroll diff" }, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, t("key")), ...runs.map((r, i) =>
        el("th", {},
          el("a", { href: routeHref(`run/${encodeURIComponent(r.run_id)}`), class: "mono" }, r.run_id),
          i === 0 ? el("span", { class: "tag", style: "margin-left:6px" }, "base") : null,
          " ", verdictBadge(r.verdict))))),
      tbody)),
    ciBox,
    ...vecNodes,
  );
}
