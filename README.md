<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo.svg" alt="evida" width="128" height="128">
  </picture>
</p>

<h1 align="center">evida</h1>

<p align="center">
  <a href="https://github.com/kurmetov/evida/actions/workflows/ci.yml"><img src="https://github.com/kurmetov/evida/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/dependencies-0-brightgreen" alt="Zero Dependencies"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-lightgrey" alt="License: MIT"></a>
</p>

File-based research & experiment tracking with a local offline browser. No database, no
server to keep running, no dependencies beyond the Python standard library.

- **Tracking:** `Run` writes one directory per run grouped by experiment (`runs/<experiment>/<run_id>/`) with config, git state (excluding `runs/` and `dirty_ignore`), economical untracked-only code snapshots, metrics, optional system VRAM/RAM (`log_sys()`), and scientific verdict / baseline links. Zero-friction CLI: `evida wrap` and `evida record`.
- **Browser:** `evida` serves a local offline UI (no external CDN, XSS-safe Markdown, CSRF-protected `POST`s) with sortable/filterable summary metrics and deltas, live streaming for running jobs (`metrics.jsonl` + `stdout.log`), pivot heatmaps (`last` / `max` / `min` step aggregation), run comparison with 95% CI and per-class/confusion-matrix diffs, and nested markdown docs (`docs/experiments/*.md`).
- **Data:** tables (CSV, JSON, JSONL, Parquet, …) with column statistics and **Dataset Hygiene Audit** (exact/text duplicates, label conflicts, invisible/bidi Unicode & LLM special tokens, two-table leakage & distribution shift), plus graphs (edge lists, GraphML, GEXF, GML, node-link JSON, MatrixMarket, `edge_index` NPZ) with interactive ego networks.
- **Hub & MCP:** one `evida hub` home screen across all your research repos (cards with live `running` status, best metric, verdicts, cross-project search) + zero-dependency stdio `evida mcp` server for AI agents.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/hub-dark.png">
  <img src="docs/screenshots/hub.png" alt="Research Hub">
</picture>

| | |
|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/runs-dark.png"><img src="docs/screenshots/runs.png" alt="Runs"></picture> | ![Compare runs](docs/screenshots/compare.png) |
| ![Metric pivot](docs/screenshots/metrics-pivot.png) | ![Pre-registration next to the run](docs/screenshots/run-overview.png) |
| ![Dataset hygiene audit](docs/screenshots/data-audit.png) | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/data-graph-dark.png"><img src="docs/screenshots/data-graph.png" alt="Graph dataset"></picture> |
| ![Training curves](docs/screenshots/metrics-curves.png) | ![Structured docs/experiments](docs/screenshots/docs.png) |

Try the interactive demo locally with `uv run python examples/make_demo.py /tmp/evida-demo && uv run evida -C /tmp/evida-demo`, or regenerate screenshots with `uv run python examples/screenshots.py` (needs Chrome or Chromium).

## Install

```bash
uv add git+https://github.com/kurmetov/evida      # or: pip install git+https://github.com/kurmetov/evida
```

## Track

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

Or without touching training code at all:

```bash
evida wrap --exp baseline --tag step=E1 -- python train.py --lr 3e-4
evida record --exp external_eval -m bal_acc=0.842 -m lb=0.831 --baseline <id> --verdict accepted
```

- Runs go to `$EVIDA_ROOT` if set, else `<git root>/runs/<experiment>/<run_id>/` (legacy flat `runs/<run_id>/` is still read seamlessly).
- `snapshot="untracked"` (default) archives only untracked source files since `git.diff` already records tracked edits. Pass `snapshot="all"` or `snapshot=False` to override.
- `require_clean=True` aborts before starting if the git tree is dirty (excluding `runs/` and `dirty_ignore`).
- `Run.finalize(run_dir, status="partial")` or `evida close <run_id>` cleanly closes an interrupted run.

## Agent-friendly CLI

All read/write commands accept `--json` (+ `--compact` for single-line token-saving output) and **run selectors** (`latest`, `latest:<exp>`, `best:<metric>`, `min:<metric>`, or any unique prefix/substring):

```bash
evida                                                    # serve on http://127.0.0.1:5050
evida brief --json --compact                             # 1-call context: best, active, recent, closed/rejected directions
evida find-dup --exp sweep --config lr=3e-4 --json       # check if a config was already tried (or --exact hash)
evida ls --config aug=mixup --q lora --fields run_id,verdict,summary.val_acc --json --compact
evida show latest --metrics-tail 20 --log --json         # bounded metrics tail + log
evida best --metric val_acc -n 5 --json                  # leaderboard (--min for loss)
evida diff best:val_acc latest --json                    # config, scalars, delta, 95% CI, vector/matrix diff
evida prereg E4 --title "LoRA r=16" --hypothesis "..."   # create docs/experiments/E4_....md
evida link latest E4 --result "val_acc=0.921 (+0.016)"   # attach run_id & result to prereg doc
evida verdict latest accepted --note "ships"             # set scientific verdict / baseline / note
evida close latest --status partial                      # finalize an interrupted run
evida reindex                                            # rebuild registry.jsonl strictly from existing runs
evida archive <ref>                                      # move run to aside/ and clean registry.jsonl
evida audit                                              # provenance audit (prereg citations vs runs & git)
evida audit data/train.csv --compare data/ext.csv --json # dataset hygiene & leakage audit
evida init --skill                                       # write evida.toml and/or .claude/skills/evida/SKILL.md
```

## Multi-project Research Hub & MCP

Browse all your research repositories from one home screen (cards with live `running` status, best metric, verdicts, and cross-project search across runs, configs, notes, and docs):

```bash
evida hub scan ~/dev ~/study      # register parent folders to auto-discover projects
evida hub add /path/to/project    # register a single project (also done automatically by `evida init`)
evida hub                         # serve the Hub home screen on http://127.0.0.1:5050
evida hub ls --json               # list all researches & running jobs in terminal
evida hub search "focal" --json   # search across all projects' runs and docs
```

Connect any MCP-compatible agent (Claude Code, Antigravity, Cursor) to query all registered researches cross-project via zero-dependency stdio JSON-RPC:

```json
{
  "mcpServers": {
    "evida": { "command": "evida", "args": ["mcp"] }
  }
}
```

<details>
<summary>MCP tools (10)</summary>

| Tool | Purpose |
|---|---|
| `hub_projects` | List registered projects with active runs, totals, best metrics, verdicts, and last activity |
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

## Configure: `evida.toml` (all keys optional)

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

## Run directory format (version 1)

```text
runs/
  registry.jsonl                         flock-protected index read by Board (rebuild with `evida reindex`)
  <experiment>/
    <YYYYmmdd-HHMMSS>_<experiment>/
      config.json                        the config passed to Run
      meta.json                          format, experiment, tags, dims, context_keys, pid, baseline,
                                         verdict, note, started_at, git_commit, git_dirty, argv, host, packages
      git.diff                           `git diff HEAD` excluding runs/ and dirty_ignore
      code_snapshot.tar.gz               untracked non-ignored files by default (≤ 1 MiB each, ≤ 50 MiB total)
      metrics.jsonl                      one object per `log` / `log_sys` call (+ "_t": seconds since start)
      stdout.log                         captured output from `evida wrap`
      summary.json                       {"status": "ok"|"failed"|"partial", "elapsed_s": ..., ...}
      artifacts/                         your large outputs (git-ignore `runs/**/artifacts/`)
```

## Security

The server binds to `127.0.0.1` by default, serves only files inside run directories, `docs/`, and configured `datasets` folders, never unpickles `.pkl`/`.pt`/`.joblib`, rejects XML entity declarations in GraphML/GEXF, escapes all raw HTML in Markdown, and requires `X-Evida: 1` (+ same-origin check) on all `POST` requests. Do not expose the server on a public interface.

## License

[MIT](LICENSE)
