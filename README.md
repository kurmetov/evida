<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
  <img src="docs/banner.svg" alt="evida — File-based research & experiment tracking" width="100%">
</picture>

<br>

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-2a78d6?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(stdlib)-16a34a?style=for-the-badge)](pyproject.toml)
[![MCP Ready](https://img.shields.io/badge/MCP-stdio%20JSON--RPC-7c3aed?style=for-the-badge)](#multi-project-hub--mcp)
[![License: MIT](https://img.shields.io/badge/license-MIT-475569?style=for-the-badge)](LICENSE)

<p>
  <b>No database. No background server. Just plain files, a fast offline UI, and an agent-ready CLI/MCP.</b>
</p>

<p>
  <a href="#why-evida">Features</a> &nbsp;·&nbsp;
  <a href="#screenshots">Screenshots</a> &nbsp;·&nbsp;
  <a href="#quickstart">Quickstart</a> &nbsp;·&nbsp;
  <a href="#agent-friendly-cli">CLI</a> &nbsp;·&nbsp;
  <a href="#multi-project-hub--mcp">Hub &amp; MCP</a> &nbsp;·&nbsp;
  <a href="#configuration">Config</a> &nbsp;·&nbsp;
  <a href="#run-directory-format">Format</a>
</p>

</div>

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/runs-dark.png">
    <img src="docs/screenshots/runs.png" alt="evida runs dashboard" width="100%">
  </picture>
</p>

---

## Why evida

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>File-based Tracking</h3>
      One directory per run (<code>runs/&lt;experiment&gt;/&lt;run_id&gt;/</code>) with config, git diff, untracked-only code snapshots, metrics, optional VRAM/RAM (<code>log_sys()</code>), verdicts &amp; baselines. Zero-code tracking via <code>evida wrap</code> and <code>evida record</code>.
    </td>
    <td width="50%" valign="top">
      <h3>Local Offline Browser</h3>
      Fast stdlib HTTP UI (no CDN, light/dark themes, XSS-safe Markdown, CSRF-protected <code>POST</code>s) with baseline deltas, live streaming for running jobs, pivot heatmaps, 95% CI &amp; confusion-matrix diffs, and nested <code>docs/experiments/*.md</code>.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Data &amp; Hygiene Audit</h3>
      Inspect tables (CSV, JSON, JSONL, Parquet, …) with column profiles and <b>Dataset Hygiene Audit</b> (duplicates, label conflicts, invisible/bidi Unicode &amp; LLM tokens, two-table leakage &amp; shift), plus interactive graph ego networks.
    </td>
    <td width="50%" valign="top">
      <h3>Research Hub &amp; MCP</h3>
      One <code>evida hub</code> home screen across all your research repos (live running status, best metrics, verdicts, cross-project search) plus a zero-dependency stdio <code>evida mcp</code> server for AI coding agents.
    </td>
  </tr>
</table>

---

## Screenshots

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/hub-dark.png">
    <img src="docs/screenshots/hub.png" alt="Multi-project Research Hub" width="100%">
  </picture>
  <br>
  <sub><b>Research Hub</b> — live running jobs, best metrics, verdicts, and cross-project search across all repos</sub>
</p>

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/compare.png" alt="Compare runs">
      <br><sub><b>Run Comparison</b> — config diff, deltas &amp; confusion-matrix diff</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/metrics-pivot.png" alt="Metric pivot heatmap">
      <br><sub><b>Metric Pivot Heatmap</b> — slice &amp; aggregate sweeps over seeds</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/metrics-curves.png" alt="Training curves">
      <br><sub><b>Training Curves</b> — interactive step plots &amp; step aggregation</sub>
    </td>
    <td align="center" width="50%">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/data-graph-dark.png">
        <img src="docs/screenshots/data-graph.png" alt="Graph dataset viewer">
      </picture>
      <br><sub><b>Graph Viewer</b> — degree distributions &amp; interactive ego networks</sub>
    </td>
  </tr>
</table>

<details>
<summary><b>More screenshots</b> — Run overview &amp; pre-registration, Dataset hygiene audit, Column profiles, Experiment docs</summary>
<br>
<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/run-overview.png" alt="Run overview and pre-registration">
      <br><sub><b>Run Overview</b> — verdicts, baselines &amp; linked pre-registration</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/data-audit.png" alt="Dataset hygiene audit">
      <br><sub><b>Dataset Hygiene Audit</b> — duplicates, label conflicts, tokens &amp; leakage</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/data-columns.png" alt="Column profiles">
      <br><sub><b>Column Profiles</b> — distributions, missingness &amp; summary stats</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/docs.png" alt="Structured experiment docs">
      <br><sub><b>Experiment Docs</b> — nested <code>docs/experiments/*.md</code> viewer</sub>
    </td>
  </tr>
</table>
</details>

> **Try the interactive demo locally:**
> ```bash
> uv run python examples/make_demo.py /tmp/evida-demo && uv run evida -C /tmp/evida-demo
> ```
> Regenerate screenshots with `uv run python examples/screenshots.py` (needs Chrome or Chromium).

---

## Quickstart

### Install

```bash
uv add git+https://github.com/kurmetov/evida
# or: pip install git+https://github.com/kurmetov/evida
```

Scaffold `evida.toml` (and optionally `.claude/skills/evida/SKILL.md`):

```bash
evida init --skill
```

### Track in Python

```python
from evida import Run

grid = {"lr": [1e-3, 1e-4], "seeds": [0, 1, 2]}
with Run("sweep_lr", {"model": "small", "grid": grid}, tags={"step": "S1.2"}, baseline=prev_id) as run:
    for lr in grid["lr"]:
        for seed in grid["seeds"]:
            for step in range(100):
                run.log({"loss": ...}, lr=lr, seed=seed, step=step)
            run.log_sys(lr=lr, seed=seed)
    run.finish({"val_acc": 0.912}, verdict="accepted")
```

### Or without touching training code

```bash
evida wrap --exp baseline --tag step=E1 -- python train.py --lr 3e-4
evida record --exp external_eval -m bal_acc=0.842 -m lb=0.831 --baseline <id> --verdict accepted
```

- Runs go to `$EVIDA_ROOT` if set, else `<git root>/runs/<experiment>/<run_id>/` (legacy flat `runs/<run_id>/` is still read seamlessly).
- `snapshot="untracked"` (default) archives only untracked source files since `git.diff` already records tracked edits. Pass `snapshot="all"` or `snapshot=False` to override.
- `require_clean=True` aborts before starting if the git tree is dirty (excluding `runs/` and `dirty_ignore`).
- `Run.finalize(run_dir, status="partial")` or `evida close <run_id>` cleanly closes an interrupted run.

---

## Agent-friendly CLI

All read/write commands accept `--json` (`+ --compact` for single-line token-saving output) and **run selectors** (`latest`, `latest:<exp>`, `best:<metric>`, `min:<metric>`, or any unique prefix/substring):

```bash
# Browse & inspect
evida                                                    # serve UI on http://127.0.0.1:5050
evida brief --json --compact                             # 1-call context: best, active, recent, rejected directions
evida ls --config aug=mixup --q lora \
         --fields run_id,verdict,summary.val_acc --json --compact
evida show latest --metrics-tail 20 --log --json         # bounded metrics tail + stdout log
evida best --metric val_acc -n 5 --json                  # leaderboard (--min for loss)
evida diff best:val_acc latest --json                    # config, scalars, delta, 95% CI, vector/matrix diff
evida find-dup --exp sweep --config lr=3e-4 --json       # check if a config was already tried (or --exact hash)

# Pre-register & record decisions
evida prereg E4 --title "LoRA r=16" --hypothesis "..."   # create docs/experiments/E4_....md
evida link latest E4 --result "val_acc=0.921 (+0.016)"   # attach run_id & result to prereg doc
evida verdict latest accepted --note "ships"             # set scientific verdict / baseline / note

# Audit & maintain
evida audit                                              # provenance audit (prereg citations vs runs & git)
evida audit data/train.csv --compare data/ext.csv --json # dataset hygiene & leakage audit
evida close latest --status partial                      # finalize an interrupted run
evida reindex                                            # rebuild registry.jsonl strictly from existing runs
evida archive <ref>                                      # move run to aside/ and clean registry.jsonl
```

---

## Multi-project Hub & MCP

Browse all your research repositories from one home screen — live `running` status, best metric, verdicts, and cross-project search across runs, configs, notes, and docs:

```bash
evida hub scan ~/dev ~/study      # register parent folders to auto-discover projects
evida hub add /path/to/project    # register a single project (also done automatically by `evida init`)
evida hub                         # serve the Hub home screen on http://127.0.0.1:5050
evida hub ls --json               # list all researches & running jobs in terminal
evida hub search "focal" --json   # search across all projects' runs and docs
```

Connect any MCP-compatible agent (Claude Code, Antigravity, Cursor) over zero-dependency stdio JSON-RPC:

```json
{
  "mcpServers": {
    "evida": { "command": "evida", "args": ["mcp"] }
  }
}
```

<details>
<summary><b>Available MCP tools (10)</b></summary>
<br>

| Tool | Purpose |
|---|---|
| `hub_projects` | List all registered projects with active runs, totals, best metrics, verdicts, and last activity |
| `hub_search` | Search runs, configs, notes, verdicts, and docs across all registered projects |
| `brief` | 1-call R&D snapshot: counts, best runs, active jobs, recent runs, and rejected/closed directions |
| `list_runs` | Filter and sort runs by experiment, status, verdict, tags, config, or free-text query |
| `show_run` | Inspect a run by ID or selector with optional `metrics_tail` and `log_bytes` |
| `diff_runs` | Compare two runs (config, scalar deltas, 95% CI, per-class vectors, confusion-matrix diff) |
| `find_dup` | Check whether a config was already tried before launching a duplicate experiment |
| `set_verdict` | Record scientific verdict (`accepted` / `rejected` / `closed` / `shipped`), note, or baseline |
| `prereg_and_link` | Create `docs/experiments/*.md` pre-registration and/or link a run and result to it |
| `audit` | Run provenance audit or dataset hygiene & two-table leakage audit |

</details>

---

## Configuration

Optional `evida.toml` at your repository root (every key is optional):

```toml
title = "my project"
lang = "en"                          # "en" | "ru"
runs = "runs"
docs = "docs"                        # supports nested folders (e.g. docs/experiments/*.md)
doc_order = ["plan", "experiments"]
prereg = ["docs/experiments"]        # directory (one .md per experiment) or file(s)
prereg_tag = "step"
summary_cols = ["bal_acc", "lb"]     # columns in Runs table & `evida ls`
dirty_ignore = ["docs/", "thesis/"]  # paths excluded from git_dirty & git.diff
running_window_s = 600               # fallback timeout when PID check is unavailable (remote host)
datasets = ["data"]

[sync]
label = "Pull from server"
command = "rsync -az server:project/runs/ runs/"
```

---

## Run directory format

Format version `1` — plain JSON, JSONL, and text files you can grep, diff, rsync, or archive anywhere:

```text
runs/
├── registry.jsonl                         # flock-protected index (rebuild with `evida reindex`)
└── <experiment>/
    └── <YYYYmmdd-HHMMSS>_<experiment>/
        ├── config.json                    # config passed to Run
        ├── meta.json                      # format, experiment, tags, dims, context_keys, pid, baseline,
        │                                  # verdict, note, started_at, git_commit, git_dirty, argv, host, packages
        ├── git.diff                       # `git diff HEAD` excluding runs/ and dirty_ignore
        ├── code_snapshot.tar.gz           # untracked non-ignored files by default (≤ 1 MiB each, ≤ 50 MiB total)
        ├── metrics.jsonl                  # one object per `log` / `log_sys` call (+ "_t": seconds since start)
        ├── stdout.log                     # captured output from `evida wrap`
        ├── summary.json                   # {"status": "ok"|"failed"|"partial", "elapsed_s": ..., ...}
        └── artifacts/                     # large outputs (git-ignore `runs/**/artifacts/`)
```

---

## Security

The server binds to `127.0.0.1` by default, serves only files inside run directories, `docs/`, and configured `datasets` folders, never unpickles `.pkl`/`.pt`/`.joblib`, rejects XML entity declarations in GraphML/GEXF, escapes all raw HTML in Markdown, and requires `X-Evida: 1` (+ same-origin check) on all `POST` requests. Do not expose the server on a public interface.

## License

[MIT](LICENSE)
