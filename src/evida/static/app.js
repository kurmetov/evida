"use strict";

// ---------- Docs (supports nested folders like docs/experiments/E1.md) ----------
async function pageDocs(name, gen) {
  state.docs = await api("/api/docs");
  if (gen !== state.navGen) return;
  name = name || state.docs[0]?.name;
  const groups = new Map();
  for (const d of state.docs) {
    const g = d.group || "";
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(d);
  }
  const sideNodes = [];
  for (const [g, docs] of groups) {
    sideNodes.push(el("h4", {}, g || t("navDocs")));
    for (const d of docs) {
      const href = routeHref(`docs/${d.name.split("/").map(encodeURIComponent).join("/")}`);
      sideNodes.push(el("a", { href, class: d.name === name ? "active" : "" }, el("span", {}, d.title)));
    }
  }
  setSide(...(sideNodes.length ? sideNodes : [el("h4", {}, t("navDocs"))]));
  if (!name) return setMain(el("div", { class: "empty" }, t("noDocs")));
  const d = await api(`/api/doc/${name.split("/").map(encodeURIComponent).join("/")}`);
  if (gen !== state.navGen) return;
  setMain(el("div", { class: "sub mono" }, d.path), el("div", { class: "card pad" }, md(d.text)));
}

let loadedProjectSlug = null;

function applyProjectHeader() {
  document.documentElement.lang = CFG.lang;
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

async function ensureProjectLoaded(slug, gen) {
  if (!state.hubMode) return;
  state.projectSlug = slug;
  if (!state.hubProjects.length) {
    state.hubProjects = await api("/api/hub/projects");
    if (gen !== state.navGen) return;
  }
  refreshProjectSwitcher();
  if (loadedProjectSlug !== slug) {
    CFG = { ...CFG, ...(await api("/api/config")) };
    if (gen !== state.navGen) return;
    loadedProjectSlug = slug;
    state.runs = [];
    state.docs = [];
    state.selected = new Set(sget("cmp", []));
  }
  applyProjectHeader();
}

// ---------- Router (with navigation generation guard & hub /p/<slug>/ routing) ----------
async function route() {
  const gen = ++state.navGen;
  clearLivePoll();
  hideTip();
  const rawParts = (location.hash.slice(2) || (state.hubMode ? "hub" : "runs")).split("/").map(decodeURIComponent);
  let page = rawParts[0], rest = rawParts.slice(1);

  try {
    if (state.hubMode) {
      if (page === "p" && rest[0]) {
        const slug = rest[0];
        page = rest[1] || "runs";
        rest = rest.slice(2);
        await ensureProjectLoaded(slug, gen);
        if (gen !== state.navGen) return;
      } else {
        state.projectSlug = null;
        loadedProjectSlug = null;
        applyProjectHeader();
        return await pageHub(rest[0], gen);
      }
    }

    document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === (page === "run" ? "runs" : page)));
    if (page === "runs") await pageRuns(rest[0], gen);
    else if (page === "run") await pageRun(rest[0], rest[1] || "overview", gen);
    else if (page === "compare") await pageCompare(rest[0], gen);
    else if (page === "docs") await pageDocs(rest.filter(Boolean).join("/"), gen);
    else if (page === "data") await pageData(rest[0], rest[1], rest[2], gen);
    else await pageRuns(undefined, gen);
  } catch (e) {
    if (gen === state.navGen) setMain(el("div", { class: "empty" }, `${t("error")}: ${e.message}`));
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
  const urlTheme = new URLSearchParams(location.search).get("theme");
  if (urlTheme === "dark" || urlTheme === "light") setTheme(urlTheme);
  applyProjectHeader();
  if (!state.hubMode) {
    document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.dataset.i18n); });
    state.selected = new Set(sget("cmp", []));
  }
  route();
})();
