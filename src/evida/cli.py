"""evida command line (human & agent-friendly).

    evida [serve] [-C DIR] [--port 5050] [--host 127.0.0.1] [--open]
    evida brief [--exp E] [--metric M] [-n 5] [--json] [--compact]
    evida ls [--exp E] [--status S] [--verdict V] [--tag k=v] [--config k=v] [--q TEXT]
             [--sort COL] [--asc] [--fields f1,f2] [-n 20] [--json] [--compact]
    evida find-dup [--exp E] [--config k=v] [--config-json FILE] [--exact] [--json] [--compact]
    evida show <ref> [--metrics] [--metrics-tail N] [--log N] [--fields f1,f2] [--json] [--compact]
    evida best --metric <k> [--exp E] [--status ok] [--min] [-n 5] [--json] [--compact]
    evida diff <ref1> <ref2> [--all] [--json] [--compact]
    evida wrap --exp NAME [--tag k=v] [--baseline REF] [--quiet] [--json] -- <cmd...>
    evida record --exp NAME [-m k=v] [--config k=v] [--tag k=v] [--verdict V] [--baseline REF] [--json]
    evida verdict <ref> <verdict> [--note TEXT] [--baseline REF] [--json]
    evida close <ref> [--status partial] [-m k=v] [--verdict V] [--json]
    evida prereg <ID> --title TITLE [--hypothesis H] [--prediction P] [--failure F] [--json]
    evida link <ref> <doc_or_id> [--result TEXT] [--json]
    evida reindex [--json]
    evida archive <ref> [--dest aside] [--json]
    evida audit [DATASET_PATH] [--compare PATH2] [--text-col C] [--label-col C] [--json]
    evida init [-C DIR] [--skill] [--skill-path PATH]

Run selectors (<ref>): exact run_id, `latest`, `@last`, `latest:<exp>`, `best:<metric>`,
`min:<metric>`, or any unique prefix/substring of a run_id.
"""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__
from .board import Board, flatten_dict
from .config import CONFIG_NAME, TEMPLATE, load
from .hub import Hub, add_scan_root, hub_config_path, register_project, unregister_project
from .tracking import VERDICTS, record_run, wrap_command

AGENT_SKILL = """\
---
name: evida
description: Experiment tracking, leaderboard queries, dead-end checks, and dataset hygiene via the `evida` CLI. Use when running ML experiments, checking prior results, comparing runs, or auditing datasets.
---

# evida (Agent R&D Workflow)

1. **Orient before running anything** (1 command):
   `evida brief --json --compact`
   Check `best`, `active`, and `closed_directions` so you never repeat rejected/closed ideas.

2. **Check for duplicate configs before launching**:
   `evida find-dup --exp <exp> --config lr=3e-4 --json --compact`

3. **Pre-register in `docs/experiments/`** (one file per experiment, never bloat one file):
   `evida prereg E4 --title "LoRA rank 16" --hypothesis "..." --failure "..." --json`

4. **Run without editing training code** (pure JSON on stdout; child logs go to stderr + `stdout.log`):
   `evida wrap --exp <exp> --tag step=E4 --baseline best:val_acc --json -- python train.py`
   Or post-factum: `evida record --exp <exp> -m val_acc=0.91 --baseline latest --json`

5. **Inspect, compare, decide, and link**:
   - Selectors work everywhere: `latest`, `latest:<exp>`, `best:<metric>`, `min:<metric>`, or unique id prefix.
   - `evida diff best:val_acc latest --json --compact`
   - `evida show latest --metrics-tail 20 --json --compact`
   - `evida verdict latest accepted --note "beats baseline by +0.016" --json`
   - `evida link latest E4 --result "val_acc=0.921 (+0.016)" --json`

6. **Audit provenance & data hygiene**:
   - `evida audit --json` (verify all cited runs in `docs/experiments/` exist, are `ok`, clean, live commits)
   - `evida audit data/train.csv --compare data/ext.csv --json` (dups, label conflicts, bidi/special tokens, leakage, TVD)
"""


class CLIError(Exception):
    def __init__(self, msg: str, code: str = "error", exit_code: int = 1):
        super().__init__(msg)
        self.code = code
        self.exit_code = exit_code


def _parse_val(raw: str) -> Any:
    low = raw.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null" or low == "none":
        return None
    if raw.startswith(("{", "[")):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def _parse_kv(items: list[str] | None, *, parse_types: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items or []:
        if "=" not in item:
            raise CLIError(f"expected key=value, got {item!r}", code="invalid_argument")
        k, v = item.split("=", 1)
        out[k] = _parse_val(v) if parse_types else v
    return out


def _fmt_num(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        a = abs(v)
        if a >= 1e6:
            return f"{v:.2e}"
        if a >= 100:
            return f"{v:.1f}"
        if a >= 0.01 or a == 0:
            return f"{v:.4f}"
        return f"{v:.3g}"
    return str(v)


def _fmt_dur(el: float | None) -> str:
    if el is None:
        return "-"
    return f"{el:.0f}s" if el < 60 else (f"{el / 60:.1f}m" if el < 3600 else f"{el / 3600:.1f}h")


def _print_json(obj: Any, compact: bool = False) -> None:
    if compact:
        print(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))
    else:
        print(json.dumps(obj, indent=2, ensure_ascii=False))


def _project_fields(obj: Any, fields_raw: str | None) -> Any:
    if not fields_raw:
        return obj
    fields = [f.strip() for f in fields_raw.split(",") if f.strip()]
    if not fields:
        return obj

    def pick(item: dict[str, Any]) -> dict[str, Any]:
        flat = flatten_dict(item)
        out: dict[str, Any] = {}
        for f in fields:
            if f in item:
                out[f] = item[f]
            elif f in flat:
                out[f] = flat[f]
            else:
                out[f] = None
        return out

    if isinstance(obj, list):
        return [pick(x) if isinstance(x, dict) else x for x in obj]
    return pick(obj) if isinstance(obj, dict) else obj


def _resolve(board: Board, ref: str) -> str:
    try:
        return board.resolve_run_id(ref)
    except LookupError as e:
        raise CLIError(str(e), code="not_found") from None


def _auto_metric_cols(runs: list[dict], cfg_cols: list[str], cli_cols: str | None) -> list[str]:
    if cli_cols:
        return [c.strip() for c in cli_cols.split(",") if c.strip()]
    if cfg_cols:
        return list(cfg_cols)
    counts: dict[str, int] = {}
    for r in runs:
        for k, v in flatten_dict(r.get("summary") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                counts[k] = counts.get(k, 0) + 1
    return [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4]]


def cmd_serve(args) -> None:
    from .server import make_server

    cfg = load(args.project)
    try:
        server = make_server(cfg, args.host, args.port)
    except OSError as e:
        raise CLIError(
            f"port {args.port} is busy ({e.strerror}). It may already be running: "
            f"open http://{args.host}:{args.port} or pass --port <other>.",
            code="port_busy",
        ) from None
    url = f"http://{args.host}:{server.server_address[1]}"
    src = cfg.source or "defaults (no evida.toml)"
    print(
        f"evida {__version__}: {url}\n  project: {cfg.project}\n  runs:    {cfg.runs}\n  config:  {src}",
        flush=True,
    )
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def cmd_brief(args) -> None:
    board = Board(load(args.project))
    data = board.brief(experiment=args.exp, metric=args.metric, n=args.n)
    if args.json:
        return _print_json(data, args.compact)
    st_str = ", ".join(f"{k}={v}" for k, v in sorted(data["by_status"].items()))
    vd_str = ", ".join(f"{k}={v}" for k, v in sorted(data["by_verdict"].items()))
    print(f"project: {data['project']} ({data['total_runs']} runs: {st_str or 'none'})")
    if vd_str:
        print(f"verdicts: {vd_str}")
    if data["provenance_issues"] is not None:
        print(f"provenance issues: {data['provenance_issues']}")

    def _fmt_row(r: dict) -> str:
        ms = " ".join(f"{k}={_fmt_num(v)}" for k, v in (r.get("metrics") or {}).items())
        d = f" Δ={r['delta']:+.4g}" if r.get("delta") is not None else ""
        vd = f" [{r['verdict']}]" if r.get("verdict") else ""
        nt = f" — {r['note']}" if r.get("note") else ""
        return f"  {r['run_id']} ({r['status']}){vd}  {ms}{d}{nt}".rstrip()

    if data["active"]:
        print(f"\nactive ({len(data['active'])}):")
        for r in data["active"]:
            print(_fmt_row(r))
    if data["best"]:
        print(f"\nbest by {data['metric']}:")
        for r in data["best"]:
            print(_fmt_row(r))
    if data["closed_directions"]:
        print(f"\nclosed / rejected directions ({len(data['closed_directions'])}):")
        for r in data["closed_directions"]:
            print(_fmt_row(r))
    if data["recent"]:
        print(f"\nrecent ({len(data['recent'])}):")
        for r in data["recent"]:
            print(_fmt_row(r))


def cmd_ls(args) -> None:
    cfg = load(args.project)
    runs = Board(cfg).runs(
        experiment=args.exp,
        status=args.status,
        verdict=args.verdict,
        tag=args.tag,
        config_filter=_parse_kv(args.config) if args.config else None,
        q=args.q,
        sort=args.sort,
        asc=args.asc,
    )
    if args.n > 0:
        runs = runs[: args.n]
    if args.json:
        return _print_json(_project_fields(runs, args.fields), args.compact)
    if not runs:
        print("no runs")
        return
    mcols = _auto_metric_cols(runs, cfg.summary_cols, args.metric)
    w = max(len(r["run_id"]) for r in runs)
    hdr = f"{'RUN_ID':<{w}}  {'STATUS':<10} {'VERDICT':<9} {'GIT':<11} {'DUR':>6}"
    for mc in mcols:
        hdr += f"  {mc[:12]:>12}"
    hdr += "  TAGS"
    print(hdr)
    for r in runs:
        flat = flatten_dict(r.get("summary") or {})
        delta = r.get("delta") or {}
        tags = " ".join(f"{k}={v}" for k, v in (r["tags"] or {}).items())
        dirty = "*" if r["git_dirty"] else " "
        verdict = r.get("verdict") or "-"
        line = f"{r['run_id']:<{w}}  {r['status']:<10} {verdict:<9} {(r['git_commit'] or '-'):<10}{dirty} {_fmt_dur(r['elapsed_s']):>6}"
        for mc in mcols:
            cell = _fmt_num(flat.get(mc))
            if mc in delta:
                d = delta[mc]
                cell += f"({d:+.3g})"
            line += f"  {cell:>12}"
        line += f"  {tags}"
        print(line.rstrip())


def cmd_find_dup(args) -> None:
    board = Board(load(args.project))
    cfg_wanted = _parse_kv(args.config) if args.config else {}
    if args.config_json:
        raw = json.loads(Path(args.config_json).read_text(errors="replace"))
        if not isinstance(raw, dict):
            raise CLIError("--config-json must contain a JSON object", code="invalid_argument")
        cfg_wanted = {**raw, **cfg_wanted}
    if not cfg_wanted:
        raise CLIError("pass --config k=v or --config-json FILE", code="invalid_argument")
    matches = board.find_dup(cfg_wanted, experiment=args.exp, exact=args.exact)
    if args.json:
        return _print_json(_project_fields(matches, args.fields), args.compact)
    if not matches:
        print("no matching runs")
        return
    print(f"found {len(matches)} matching run(s):")
    for r in matches:
        vd = f" [{r['verdict']}]" if r.get("verdict") else ""
        nt = f" — {r['note']}" if r.get("note") else ""
        ms = " ".join(f"{k}={_fmt_num(v)}" for k, v in list(flatten_dict(r.get("summary") or {}).items())[:4] if isinstance(v, (int, float)))
        print(f"  {r['run_id']} ({r['status']}){vd}  {ms}{nt}".rstrip())


def cmd_show(args) -> None:
    board = Board(load(args.project))
    rid = _resolve(board, args.run_id)
    r = board.run(rid)
    if r is None:
        raise CLIError(f"run not found: {rid}", code="not_found")
    if args.metrics_tail:
        r["metrics"] = board.metrics(rid, tail=args.metrics_tail)
    elif args.metrics:
        r["metrics"] = board.metrics(rid)
    if args.log:
        r["log_tail"] = board.log_tail(rid, tail=args.log)
    if args.json:
        return _print_json(_project_fields(r, args.fields), args.compact)
    m = r["meta"]
    print(f"run_id:     {r['run_id']}")
    print(f"experiment: {m.get('experiment')}")
    print(f"status:     {r['status']}  verdict: {m.get('verdict') or '-'}")
    if m.get("baseline"):
        print(f"baseline:   {m['baseline']}")
    if m.get("note"):
        print(f"note:       {m['note']}")
    print(f"git:        {m.get('git_commit') or '-'} (dirty={m.get('git_dirty')})")
    print(f"started:    {m.get('started_at')}  elapsed: {_fmt_dur(r['summary'].get('elapsed_s'))}")
    if m.get("tags"):
        print("tags:       " + " ".join(f"{k}={v}" for k, v in m["tags"].items()))
    flat = flatten_dict({k: v for k, v in r["summary"].items() if k not in ("status", "elapsed_s")})
    if flat:
        print("\nsummary:")
        for k, v in flat.items():
            d = r["delta"].get(k)
            ds = f"  (delta {d:+.4g})" if d is not None else ""
            print(f"  {k}: {_fmt_num(v)}{ds}")
    if r.get("preregistration"):
        print(f"\npreregistration ({r['preregistration']['file']}):")
        for line in r["preregistration"]["text"].splitlines()[:15]:
            print(f"  {line}")
    if args.log and r.get("log_tail", {}).get("text"):
        print("\nstdout.log:")
        print(r["log_tail"]["text"], end="")


def cmd_best(args) -> None:
    board = Board(load(args.project))
    runs = board.best(
        args.metric,
        experiment=args.exp,
        status=None if args.status == "all" else args.status,
        verdict=args.verdict,
        tag=args.tag,
        minimize=args.min,
        n=args.n,
    )
    if args.json:
        return _print_json(_project_fields(runs, args.fields), args.compact)
    if not runs:
        print(f"no runs with numeric metric '{args.metric}'")
        return
    w = max(len(r["run_id"]) for r in runs)
    for i, r in enumerate(runs, 1):
        val = flatten_dict(r.get("summary") or {}).get(args.metric)
        d = (r.get("delta") or {}).get(args.metric)
        ds = f"  delta={d:+.4g}" if d is not None else ""
        v = f"  [{r['verdict']}]" if r.get("verdict") else ""
        print(f"{i}. {r['run_id']:<{w}}  {args.metric}={_fmt_num(val)}{ds}{v}  ({r['status']})")


def cmd_diff(args) -> None:
    board = Board(load(args.project))
    id1 = _resolve(board, args.id1)
    id2 = _resolve(board, args.id2)
    res = board.compare([id1, id2])
    if res is None:
        raise CLIError(f"could not load both runs: {id1}, {id2}", code="not_found")
    if args.json:
        return _print_json(res, args.compact)
    a, b = res["runs"][0]["run_id"], res["runs"][1]["run_id"]
    print(f"A: {a}\nB: {b}\n")
    rows = [s for s in res["scalars"] if args.all or s["changed"]]
    if rows:
        wk = max(len(s["key"]) for s in rows)
        for s in rows:
            d = s["deltas"][1]
            ds = f"  Δ={d:+.4g}" if d is not None else ""
            print(f"  {s['key']:<{wk}}  {_fmt_num(s['values'][0]):>14} -> {_fmt_num(s['values'][1]):<14}{ds}")
    if res["ci95"]:
        print("\n95% CI (per-seed/fold):")
        for mk, ci in res["ci95"].items():
            kind = "paired" if ci.get("paired") else "unpaired"
            print(f"  {mk}: {ci['delta']:+.4f} ± {ci['ci95']:.4f} ({kind})")
    for vec in res["vectors"]:
        print(f"\nvector: {vec['key']} ({vec['kind']})")
        if vec["kind"] in ("map", "vector"):
            for r in vec["rows"]:
                d = r["deltas"][1]
                ds = f"  Δ={d:+.4g}" if d is not None else ""
                print(f"  {r['label']:<16} {_fmt_num(r['values'][0]):>10} -> {_fmt_num(r['values'][1]):<10}{ds}")
        elif vec["kind"] == "matrix" and vec.get("diff"):
            for row in vec["diff"]:
                print("  " + " ".join(f"{x:+7.2f}" if isinstance(x, float) and not x.is_integer() else f"{int(x):+5d}" for x in row))


def cmd_wrap(args) -> None:
    cmd = list(args.command)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise CLIError("pass a command after `--`, e.g. evida wrap --exp foo -- python train.py", code="invalid_argument")
    cfg = load(args.project)
    board = Board(cfg)
    baseline = _resolve(board, args.baseline) if args.baseline else None
    snap: Any = args.snapshot
    if snap == "false":
        snap = False
    elif snap == "true":
        snap = True
    # Keep stdout 100% pure JSON when --json is requested (send child logs to stderr, or silence with --quiet).
    tee_stream = None if args.quiet else (sys.stderr if args.json else sys.stdout)
    try:
        run, rc = wrap_command(
            experiment=args.exp,
            cmd=cmd,
            config=_parse_kv(args.config),
            tags=_parse_kv(args.tag, parse_types=False),
            baseline=baseline,
            verdict=args.verdict,
            note=args.note,
            metric_regex=args.metric_regex,
            metrics_json=args.metrics_json,
            root=cfg.runs,
            repo=cfg.project,
            snapshot=snap,
            cwd=Path.cwd(),
            require_clean=args.require_clean,
            tee_stream=tee_stream,
        )
    except RuntimeError as e:
        raise CLIError(str(e), code="dirty_tree") from None
    if args.json:
        _print_json(Board(cfg).run(run.run_id), args.compact)
    else:
        print(f"evida: recorded {run.run_id} (status={'ok' if rc == 0 else 'failed'})", file=sys.stderr)
    raise SystemExit(rc)


def cmd_record(args) -> None:
    cfg = load(args.project)
    board = Board(cfg)
    baseline = _resolve(board, args.baseline) if args.baseline else None
    summary = _parse_kv(args.metric)
    if args.summary_json:
        data = json.loads(Path(args.summary_json).read_text(errors="replace"))
        if not isinstance(data, dict):
            raise CLIError("--summary-json must contain a JSON object", code="invalid_argument")
        summary = {**data, **summary}
    run = record_run(
        experiment=args.exp,
        summary=summary,
        config=_parse_kv(args.config),
        tags=_parse_kv(args.tag, parse_types=False),
        status=args.status,
        verdict=args.verdict,
        baseline=baseline,
        note=args.note,
        elapsed_s=args.elapsed,
        root=cfg.runs,
        repo=cfg.project,
    )
    if args.json:
        _print_json(Board(cfg).run(run.run_id), args.compact)
    else:
        print(run.run_id)


def cmd_verdict(args) -> None:
    board = Board(load(args.project))
    rid = _resolve(board, args.run_id)
    baseline = _resolve(board, args.baseline) if args.baseline else None
    verdict = None if args.verdict in ("none", "clear", "-") else args.verdict
    res = board.set_verdict(
        rid,
        verdict=verdict,
        note=args.note,
        baseline=baseline,
        update_verdict=True,
        update_note=args.note is not None,
        update_baseline=args.baseline is not None,
    )
    if res is None:
        raise CLIError(f"run not found: {rid}", code="not_found")
    if args.json:
        _print_json(res, args.compact)
    else:
        print(f"{rid}: verdict={res['meta'].get('verdict') or '-'}")


def cmd_close(args) -> None:
    board = Board(load(args.project))
    rid = _resolve(board, args.run_id)
    summary = _parse_kv(args.metric) if args.metric else None
    res = board.close_run(rid, summary=summary, status=args.status, verdict=args.verdict, note=args.note)
    if res is None:
        raise CLIError(f"run not found: {rid}", code="not_found")
    if args.json:
        _print_json(res, args.compact)
    else:
        print(f"closed {rid} (status={res['status']}, elapsed={_fmt_dur(res['elapsed_s'])})")


def cmd_prereg(args) -> None:
    board = Board(load(args.project))
    try:
        res = board.create_prereg(
            args.exp_id,
            args.title,
            hypothesis=args.hypothesis,
            prediction=args.prediction,
            failure=args.failure,
            dest_dir=args.dir,
        )
    except FileExistsError as e:
        raise CLIError(str(e), code="already_exists") from None
    if args.json:
        _print_json(res, args.compact)
    else:
        print(f"created {res['path']}")


def cmd_link(args) -> None:
    board = Board(load(args.project))
    rid = _resolve(board, args.run_id)
    try:
        res = board.link_run(rid, args.doc, result=args.result)
    except LookupError as e:
        raise CLIError(str(e), code="not_found") from None
    if args.json:
        _print_json(res, args.compact)
    else:
        print(f"linked {res['run_id']} -> {res['file']}")


def cmd_reindex(args) -> None:
    res = Board(load(args.project)).reindex()
    if args.json:
        _print_json(res, args.compact)
    else:
        print(f"reindexed registry.jsonl: {res['indexed']} finished runs ({res['unfinished']} unfinished)")


def cmd_archive(args) -> None:
    board = Board(load(args.project))
    rid = _resolve(board, args.run_id)
    res = board.archive(rid, dest=args.dest)
    if res is None:
        raise CLIError(f"run not found: {rid}", code="not_found")
    if args.json:
        _print_json(res, args.compact)
    else:
        print(f"archived {rid} -> {res['moved_to']} (registry: {res['indexed']} runs)")


def cmd_audit(args) -> None:
    board = Board(load(args.project))
    if args.path:
        res = board.dataset_audit(
            args.path, member=args.member, compare_rel=args.compare,
            text_col=args.text_col, label_col=args.label_col,
        )
        if res is None:
            raise CLIError(f"dataset not found or outside allowed roots: {args.path}", code="not_found")
        if args.json:
            return _print_json(res, args.compact)
        if "error" in res:
            raise CLIError(res["error"], code="dataset_error")
        d = res["duplicates"]
        h = res["hygiene"]["totals"]
        print(f"dataset: {args.path} ({res['rows_scanned']} rows scanned, text={res['text_col']}, label={res['label_col']})")
        print(f"duplicates: exact={d['exact_rows']} ({d['exact_pct']}%), text_dups={d['text_duplicates']}, label_conflicts={d['label_conflicts']}")
        print(f"hygiene:    bidi={h['bidi']}, invisible={h['invisible']}, replacement={h['replacement']}, special_tokens={h['special_tokens']}, whitespace={h['whitespace']}")
        for a in res["alerts"]:
            print(f"  [{a['level']}] {a['msg']}")
        if res.get("compare"):
            c = res["compare"]
            print(f"compare ({args.compare}, {c['rows_b']} rows): row_overlap={c['exact_row_overlap']}, text_overlap={c['text_overlap']}")
        return

    res = board.audit_provenance()
    if args.json:
        _print_json(res, args.compact)
        if res["issues"]:
            raise SystemExit(1)
        return
    print(f"provenance audit: {res['cited_count']} cited runs across {len(res['prereg_files'])} prereg doc(s)")
    if res["issues"]:
        print(f"\nissues ({len(res['issues'])}):")
        for it in res["issues"]:
            print(f"  ✕ {it['run_id']}  ({', '.join(it['problems'])})  in {', '.join(it['files'])}")
    else:
        print("  ✓ all cited runs exist, are ok, clean, and have live git commits")
    if res["uncited_ok"]:
        print(f"\nuncited ok runs ({len(res['uncited_ok'])}):")
        for r in res["uncited_ok"][:20]:
            print(f"  - {r['run_id']} ({r['experiment']})")
    if res["issues"]:
        raise SystemExit(1)


def cmd_init(args) -> None:
    root = Path(args.project or ".").resolve()
    created = []
    if not args.skill or args.both:
        path = root / CONFIG_NAME
        if path.exists():
            if not args.skill:
                raise CLIError(f"{path} already exists", code="already_exists")
        else:
            path.write_text(TEMPLATE.format(title=root.name))
            created.append(str(path))
            try:
                register_project(root)
            except OSError:
                pass
    if args.skill:
        skill_path = Path(args.skill_path) if args.skill_path else root / ".claude" / "skills" / "evida" / "SKILL.md"
        if not skill_path.is_absolute():
            skill_path = root / skill_path
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        skill_path.write_text(AGENT_SKILL)
        created.append(str(skill_path))
    for p in created:
        print(f"created {p}")


def cmd_hub(args) -> None:
    action = getattr(args, "hub_cmd", None)
    if action == "add":
        target = Path(args.path or ".").resolve()
        if not target.is_dir():
            raise CLIError(f"directory does not exist: {target}", code="not_found")
        p = register_project(target)
        if args.json:
            return _print_json({"registered": str(p), "registry": str(hub_config_path())}, args.compact)
        print(f"registered {p} in {hub_config_path()}")
        return
    if action == "rm":
        ok = unregister_project(args.target)
        if not ok:
            raise CLIError(f"project not found in hub registry: {args.target}", code="not_found")
        if args.json:
            return _print_json({"removed": args.target}, args.compact)
        print(f"removed {args.target}")
        return
    if action == "scan":
        added = []
        for raw_root in args.roots:
            target = Path(raw_root).resolve()
            if not target.is_dir():
                raise CLIError(f"directory does not exist: {target}", code="not_found")
            added.append(str(add_scan_root(target)))
        hub = Hub()
        if args.json:
            return _print_json({"roots": added, "projects": hub.projects()}, args.compact)
        print(f"added scan root(s) {', '.join(added)} ({len(hub.slugs())} total projects)")
        return
    if action == "ls":
        hub = Hub(roots=args.root)
        cards = hub.projects()
        if args.json:
            return _print_json(cards, args.compact)
        if not cards:
            print(f"no projects registered (run `evida hub add <dir>` or `evida hub scan <dir>`)")
            return
        w = max(len(c["slug"]) for c in cards)
        for c in cards:
            run_tag = f" ● {c['running']} running" if c["running"] else ""
            best = f" {c['primary_metric']}={_fmt_num(c['best_value'])}" if c["primary_metric"] and c["best_value"] is not None else ""
            print(f"{c['slug']:<{w}}  runs={c['total_runs']:<4}{best:<22}{run_tag}  {c['path']}")
        return
    if action == "search":
        hub = Hub(roots=args.root)
        res = hub.search(args.query, verdict=args.verdict, status=args.status, limit=args.limit)
        if args.json:
            return _print_json(res, args.compact)
        print(f"search '{res['query']}': {len(res['projects'])} project(s), {len(res['runs'])} run(s), {len(res['docs'])} doc(s)")
        for r in res["runs"][:20]:
            vd = f" [{r['verdict']}]" if r.get("verdict") else ""
            nt = f" — {r['note']}" if r.get("note") else ""
            print(f"  [run] {r['project']} / {r['run_id']} ({r['status']}){vd}{nt}")
        for d in res["docs"][:10]:
            print(f"  [doc] {d['project']} / {d['path']}: {d['snippet']}")
        return

    # Default: serve the Hub browser.
    from .server import make_hub_server

    hub = Hub(roots=getattr(args, "root", None))
    try:
        server = make_hub_server(hub, args.host, args.port)
    except OSError as e:
        raise CLIError(
            f"port {args.port} is busy ({e.strerror}). Open http://{args.host}:{args.port} or pass --port <other>.",
            code="port_busy",
        ) from None
    url = f"http://{args.host}:{server.server_address[1]}"
    print(
        f"evida hub {__version__}: {url}\n  registry: {hub_config_path()}\n  projects: {len(hub.slugs())}",
        flush=True,
    )
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def cmd_mcp(args) -> None:
    from .mcp import MCPServer

    hub = Hub(roots=args.root)
    MCPServer(hub, default_project=args.project).serve_stdio()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="evida", description="File-based experiment tracking browser & agent CLI")
    ap.add_argument("--version", action="version", version=f"evida {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    def common(p, *, json_opts: bool = False):
        p.add_argument("-C", "--project", help="project directory (default: nearest evida.toml, else cwd)")
        if json_opts:
            p.add_argument("--json", action="store_true", help="output JSON")
            p.add_argument("--compact", action="store_true", help="single-line compact JSON (saves agent tokens)")

    p = sub.add_parser("serve", help="start the browser (default)")
    common(p)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5050)
    p.add_argument("--open", action="store_true", help="open in the default web browser")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("brief", help="compact R&D context snapshot (best, active, recent, closed/rejected)")
    common(p, json_opts=True)
    p.add_argument("--exp", help="scope to one experiment")
    p.add_argument("--metric", "-m", help="primary metric for leaderboard")
    p.add_argument("-n", type=int, default=5, help="entries per section")
    p.set_defaults(fn=cmd_brief)

    p = sub.add_parser("ls", help="list runs with summary metrics, filtering, config search, and sorting")
    common(p, json_opts=True)
    p.add_argument("-n", type=int, default=20, help="max runs to show (0 = all)")
    p.add_argument("--exp", help="filter by experiment")
    p.add_argument("--status", help="filter by status (ok/failed/running/incomplete/partial)")
    p.add_argument("--verdict", help="filter by scientific verdict (accepted/rejected/closed/shipped/none)")
    p.add_argument("--tag", action="append", help="filter by tag (k=v or k); repeatable")
    p.add_argument("--config", action="append", help="filter by config.json key=value (supports dotted keys); repeatable")
    p.add_argument("--q", help="free-text search across run_id, tags, note, verdict, config")
    p.add_argument("--sort", help="sort by metric or column name")
    p.add_argument("--asc", action="store_true", help="sort ascending")
    p.add_argument("--metric", help="comma-separated summary metric columns to show")
    p.add_argument("--fields", help="comma-separated fields to project in --json output")
    p.set_defaults(fn=cmd_ls)

    p = sub.add_parser("find-dup", help="check if a config was already run (prevents repeating experiments)")
    common(p, json_opts=True)
    p.add_argument("--exp", help="limit to one experiment")
    p.add_argument("--config", action="append", help="config key=value to match (repeatable)")
    p.add_argument("--config-json", help="JSON file with config to check")
    p.add_argument("--exact", action="store_true", help="require exact canonical config_hash match")
    p.add_argument("--fields", help="comma-separated fields to project in --json output")
    p.set_defaults(fn=cmd_find_dup)

    p = sub.add_parser("show", help="show full run details (supports latest, best:<m>, prefix selectors)")
    common(p, json_opts=True)
    p.add_argument("run_id", help="run_id or selector (latest, latest:<exp>, best:<metric>, prefix)")
    p.add_argument("--metrics", action="store_true", help="include all metrics.jsonl rows")
    p.add_argument("--metrics-tail", type=int, default=0, help="include only last N rows of metrics.jsonl")
    p.add_argument("--log", type=int, nargs="?", const=8192, default=0, help="include tail of stdout.log (bytes)")
    p.add_argument("--fields", help="comma-separated fields to project in --json output")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("best", help="show top runs ranked by a summary metric")
    common(p, json_opts=True)
    p.add_argument("--metric", "-m", required=True, help="metric key in summary.json (supports dotted keys)")
    p.add_argument("--exp")
    p.add_argument("--status", default="ok", help="status filter (default: ok, or 'all')")
    p.add_argument("--verdict")
    p.add_argument("--tag", action="append")
    p.add_argument("--min", action="store_true", help="lower is better (e.g. loss)")
    p.add_argument("-n", type=int, default=5)
    p.add_argument("--fields", help="comma-separated fields to project in --json output")
    p.set_defaults(fn=cmd_best)

    p = sub.add_parser("diff", help="compare two runs (supports selectors like `best:val_acc latest`)")
    common(p, json_opts=True)
    p.add_argument("id1")
    p.add_argument("id2")
    p.add_argument("--all", action="store_true", help="show unchanged keys too")
    p.set_defaults(fn=cmd_diff)

    p = sub.add_parser("wrap", help="run any command inside a tracked run (stdout.log + metric parsing)")
    common(p, json_opts=True)
    p.add_argument("--exp", required=True, help="experiment name")
    p.add_argument("--tag", action="append", help="tag k=v (repeatable)")
    p.add_argument("--config", action="append", help="config k=v (repeatable)")
    p.add_argument("--baseline", "--parent", dest="baseline", help="baseline run_id or selector")
    p.add_argument("--verdict", help=f"verdict ({'/'.join(VERDICTS)})")
    p.add_argument("--note", help="short note")
    p.add_argument("--metric-regex", help="regex with named groups or (key, value) groups to parse metrics")
    p.add_argument("--metrics-json", help="path to JSON file merged into summary.json on exit")
    p.add_argument("--snapshot", default="untracked", help="untracked | all | false")
    p.add_argument("--require-clean", action="store_true", help="abort if git tree is dirty")
    p.add_argument("--quiet", "-q", action="store_true", help="do not echo child output to terminal (still writes stdout.log)")
    p.add_argument("command", nargs=argparse.REMAINDER, help="command after `--`")
    p.set_defaults(fn=cmd_wrap)

    p = sub.add_parser("record", help="record a finished run post-factum without code edits")
    common(p, json_opts=True)
    p.add_argument("--exp", required=True, help="experiment name")
    p.add_argument("-m", "--metric", action="append", help="summary metric k=v (repeatable)")
    p.add_argument("--summary-json", help="JSON file with summary metrics")
    p.add_argument("--config", action="append", help="config k=v (repeatable)")
    p.add_argument("--tag", action="append", help="tag k=v (repeatable)")
    p.add_argument("--status", default="ok")
    p.add_argument("--verdict", help=f"verdict ({'/'.join(VERDICTS)})")
    p.add_argument("--baseline", "--parent", dest="baseline", help="baseline run_id or selector")
    p.add_argument("--note")
    p.add_argument("--elapsed", type=float, default=0.0)
    p.set_defaults(fn=cmd_record)

    p = sub.add_parser("verdict", help="set scientific verdict / note / baseline on a run")
    common(p, json_opts=True)
    p.add_argument("run_id", help="run_id or selector")
    p.add_argument("verdict", help=f"{'/'.join(VERDICTS)} or 'none' to clear")
    p.add_argument("--note")
    p.add_argument("--baseline", "--parent", dest="baseline")
    p.set_defaults(fn=cmd_verdict)

    p = sub.add_parser("close", help="finalize an interrupted / incomplete run")
    common(p, json_opts=True)
    p.add_argument("run_id", help="run_id or selector")
    p.add_argument("--status", default="partial")
    p.add_argument("-m", "--metric", action="append", help="summary metric k=v (repeatable)")
    p.add_argument("--verdict")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_close)

    p = sub.add_parser("prereg", help="create a per-experiment pre-registration doc in docs/experiments/")
    common(p, json_opts=True)
    p.add_argument("exp_id", help="experiment identifier, e.g. E4 or R042")
    p.add_argument("--title", required=True, help="short experiment title")
    p.add_argument("--hypothesis", help="hypothesis being tested")
    p.add_argument("--prediction", help="expected quantitative outcome")
    p.add_argument("--failure", help="failure criterion")
    p.add_argument("--dir", help="target directory (default: prereg dir or docs/experiments)")
    p.set_defaults(fn=cmd_prereg)

    p = sub.add_parser("link", help="link a run_id (and optional result) into a pre-registration doc")
    common(p, json_opts=True)
    p.add_argument("run_id", help="run_id or selector")
    p.add_argument("doc", help="doc path, doc name, or experiment id prefix (e.g. E4)")
    p.add_argument("--result", help="short result text to fill into **Result.**")
    p.set_defaults(fn=cmd_link)

    p = sub.add_parser("reindex", help="rebuild registry.jsonl strictly from existing run directories")
    common(p, json_opts=True)
    p.set_defaults(fn=cmd_reindex)

    p = sub.add_parser("archive", help="move a run out of runs/ and clean registry.jsonl")
    common(p, json_opts=True)
    p.add_argument("run_id", help="run_id or selector")
    p.add_argument("--dest", default="aside", help="destination folder relative to project root (default: aside)")
    p.set_defaults(fn=cmd_archive)

    p = sub.add_parser("audit", help="provenance audit (no args) or dataset hygiene audit (with path)")
    common(p, json_opts=True)
    p.add_argument("path", nargs="?", help="optional dataset path (omit for provenance audit)")
    p.add_argument("--member", help="npz / node-link member")
    p.add_argument("--compare", help="second dataset path for distribution/leakage comparison")
    p.add_argument("--text-col")
    p.add_argument("--label-col")
    p.set_defaults(fn=cmd_audit)

    p = sub.add_parser("init", help=f"create a {CONFIG_NAME} template (and/or agent SKILL.md with --skill)")
    common(p)
    p.add_argument("--skill", action="store_true", help="write an agent SKILL.md into .claude/skills/evida/SKILL.md")
    p.add_argument("--skill-path", help="custom path for --skill output")
    p.add_argument("--both", action="store_true", help="create both config and skill")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("hub", help="multi-project Research Hub browser, registry, and cross-project search")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5050)
    p.add_argument("--open", action="store_true", help="open in the default web browser")
    p.add_argument("--root", action="append", help="extra directory to scan for evida projects (repeatable)")
    p.set_defaults(fn=cmd_hub, hub_cmd=None)
    hsub = p.add_subparsers(dest="hub_cmd")

    hp = hsub.add_parser("add", help="register a project directory in the hub")
    hp.add_argument("path", nargs="?", help="project directory (default: cwd)")
    hp.add_argument("--json", action="store_true")
    hp.add_argument("--compact", action="store_true")
    hp.set_defaults(fn=cmd_hub)

    hp = hsub.add_parser("rm", help="unregister a project from the hub")
    hp.add_argument("target", help="project path or slug")
    hp.add_argument("--json", action="store_true")
    hp.add_argument("--compact", action="store_true")
    hp.set_defaults(fn=cmd_hub)

    hp = hsub.add_parser("scan", help="add one or more root directories to auto-discover evida projects")
    hp.add_argument("roots", nargs="+", help="parent folder(s) (e.g. ~/study ~/dev)")
    hp.add_argument("--json", action="store_true")
    hp.add_argument("--compact", action="store_true")
    hp.set_defaults(fn=cmd_hub)

    hp = hsub.add_parser("ls", help="list registered research projects")
    hp.add_argument("--root", action="append")
    hp.add_argument("--json", action="store_true")
    hp.add_argument("--compact", action="store_true")
    hp.set_defaults(fn=cmd_hub)

    hp = hsub.add_parser("search", help="search runs, configs, notes, and docs across all projects")
    hp.add_argument("query")
    hp.add_argument("--verdict")
    hp.add_argument("--status")
    hp.add_argument("--limit", type=int, default=30)
    hp.add_argument("--root", action="append")
    hp.add_argument("--json", action="store_true")
    hp.add_argument("--compact", action="store_true")
    hp.set_defaults(fn=cmd_hub)

    p = sub.add_parser("mcp", help="start zero-dependency stdio MCP server (JSON-RPC 2.0) for agents")
    common(p)
    p.add_argument("--root", action="append", help="extra directory to scan for hub projects")
    p.set_defaults(fn=cmd_mcp)

    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        argv = ["serve", *argv]
    args = ap.parse_args(argv)
    try:
        args.fn(args)
    except CLIError as e:
        if getattr(args, "json", False):
            _print_json({"error": str(e), "code": e.code}, getattr(args, "compact", False))
        else:
            print(f"evida: {e}", file=sys.stderr)
        raise SystemExit(e.exit_code) from None


if __name__ == "__main__":
    main()
