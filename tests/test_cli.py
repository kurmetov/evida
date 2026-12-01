import json
import sys

import pytest

from evida import Run
from evida.board import Board
from evida.cli import main
from evida.config import load


def _run_cli(argv, capsys):
    try:
        main(argv)
        rc = 0
    except SystemExit as e:
        rc = int(e.code) if isinstance(e.code, int) else 1
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_cli_record_ls_show_best_diff_verdict(tmp_path, capsys):
    (tmp_path / "evida.toml").write_text('summary_cols = ["bal_acc", "loss"]\n')

    rc, out, _ = _run_cli([
        "record", "-C", str(tmp_path), "--exp", "cls",
        "-m", "bal_acc=0.81", "-m", "loss=0.45", "--config", "lr=0.001", "--config", "aug=none",
        "--tag", "step=E1", "--verdict", "accepted", "--json",
    ], capsys)
    assert rc == 0
    r1 = json.loads(out)["run_id"]

    rc, out, _ = _run_cli([
        "record", "-C", str(tmp_path), "--exp", "cls",
        "-m", "bal_acc=0.87", "-m", "loss=0.31", "--config", "lr=0.0003", "--config", "aug=mixup",
        "--baseline", "latest", "--tag", "step=E2", "--json",
    ], capsys)
    assert rc == 0
    r2 = json.loads(out)["run_id"]

    # ls --json + --sort + --config + --q + --fields + --compact
    rc, out, _ = _run_cli(["ls", "-C", str(tmp_path), "--sort", "bal_acc", "--json"], capsys)
    assert rc == 0
    rows = json.loads(out)
    assert [r["run_id"] for r in rows] == [r2, r1]
    assert rows[0]["delta"]["bal_acc"] == pytest.approx(0.06)

    rc, out, _ = _run_cli([
        "ls", "-C", str(tmp_path), "--config", "aug=mixup", "--fields", "run_id,summary.bal_acc", "--json", "--compact",
    ], capsys)
    assert rc == 0 and "\n" not in out.strip()
    proj = json.loads(out)
    assert proj == [{"run_id": r2, "summary.bal_acc": 0.87}]

    rc, out, _ = _run_cli(["ls", "-C", str(tmp_path), "--q", "mixup", "--json"], capsys)
    assert rc == 0 and [r["run_id"] for r in json.loads(out)] == [r2]

    # best (--max and --min)
    rc, out, _ = _run_cli(["best", "-C", str(tmp_path), "--metric", "bal_acc", "-n", "1", "--json"], capsys)
    assert rc == 0 and json.loads(out)[0]["run_id"] == r2
    rc, out, _ = _run_cli(["best", "-C", str(tmp_path), "--metric", "loss", "--min", "-n", "1", "--json"], capsys)
    assert rc == 0 and json.loads(out)[0]["run_id"] == r2

    # diff using selectors (min:bal_acc vs best:bal_acc)
    rc, out, _ = _run_cli(["diff", "-C", str(tmp_path), "min:bal_acc", "best:bal_acc", "--json"], capsys)
    assert rc == 0
    diff = json.loads(out)
    row = next(s for s in diff["scalars"] if s["key"] == "summary.bal_acc")
    assert row["deltas"][1] == pytest.approx(0.06)

    # verdict & show using `latest` selector
    rc, out, _ = _run_cli(["verdict", "-C", str(tmp_path), "latest", "shipped", "--note", "best lb", "--json"], capsys)
    assert rc == 0 and json.loads(out)["meta"]["verdict"] == "shipped"
    rc, out, _ = _run_cli(["show", "-C", str(tmp_path), "latest:cls", "--json"], capsys)
    assert rc == 0 and json.loads(out)["meta"]["note"] == "best lb"


def test_cli_agent_brief_find_dup_prereg_link_and_errors(tmp_path, capsys):
    (tmp_path / "evida.toml").write_text('summary_cols = ["val_acc"]\nprereg = ["docs/experiments"]\n')

    # Rejected dead-end run + better run with metrics.jsonl.
    with Run("tune", {"lr": 0.01, "model": "tiny"}, root=tmp_path / "runs", repo=tmp_path,
             verdict="rejected", note="diverged at epoch 3") as bad:
        bad.finish({"val_acc": 0.51})
    with Run("tune", {"lr": 0.0003, "model": "base"}, root=tmp_path / "runs", repo=tmp_path,
             verdict="accepted", note="stable") as good:
        for step in range(5):
            good.log({"loss": 1.0 - 0.1 * step}, step=step)
        good.finish({"val_acc": 0.91})

    # brief --json --compact gives best + closed_directions in one call.
    rc, out, _ = _run_cli(["brief", "-C", str(tmp_path), "--json", "--compact"], capsys)
    assert rc == 0 and "\n" not in out.strip()
    brief = json.loads(out)
    assert brief["total_runs"] == 2
    assert brief["best"][0]["run_id"] == good.run_id
    assert len(brief["closed_directions"]) == 1
    assert brief["closed_directions"][0]["note"] == "diverged at epoch 3"

    # find-dup catches duplicate configs (subset and exact config_hash).
    rc, out, _ = _run_cli(["find-dup", "-C", str(tmp_path), "--config", "lr=0.01", "--json"], capsys)
    assert rc == 0 and [r["run_id"] for r in json.loads(out)] == [bad.run_id]
    rc, out, _ = _run_cli(["find-dup", "-C", str(tmp_path), "--config", "lr=0.01", "--config", "model=tiny", "--exact", "--json"], capsys)
    assert rc == 0 and [r["run_id"] for r in json.loads(out)] == [bad.run_id]
    rc, out, _ = _run_cli(["find-dup", "-C", str(tmp_path), "--config", "lr=0.01", "--exact", "--json"], capsys)
    assert rc == 0 and json.loads(out) == []

    # show --metrics-tail limits context window size.
    rc, out, _ = _run_cli(["show", "-C", str(tmp_path), "best:val_acc", "--metrics-tail", "2", "--json"], capsys)
    assert rc == 0
    shown = json.loads(out)
    assert [m["step"] for m in shown["metrics"]] == [3, 4]

    # prereg + link creates per-experiment file and connects run_id.
    rc, out, _ = _run_cli([
        "prereg", "-C", str(tmp_path), "E4", "--title", "Base LR",
        "--hypothesis", "Lower lr stabilizes", "--failure", "val_acc < 0.85", "--json",
    ], capsys)
    assert rc == 0
    doc_path = json.loads(out)["path"]
    assert doc_path.startswith("docs/experiments/E4_")

    rc, out, _ = _run_cli(["link", "-C", str(tmp_path), "best:val_acc", "E4", "--result", "val_acc=0.91", "--json"], capsys)
    assert rc == 0 and json.loads(out)["run_id"] == good.run_id
    assert Board(load(tmp_path)).run(good.run_id)["preregistration"]["file"] == doc_path

    # Structured JSON error on missing selector.
    rc, out, _ = _run_cli(["show", "-C", str(tmp_path), "does-not-exist", "--json"], capsys)
    assert rc == 1
    err = json.loads(out)
    assert err["code"] == "not_found" and "does-not-exist" in err["error"]

    # init --skill writes SKILL.md.
    rc, out, _ = _run_cli(["init", "-C", str(tmp_path), "--skill"], capsys)
    assert rc == 0 and (tmp_path / ".claude" / "skills" / "evida" / "SKILL.md").is_file()


def test_cli_wrap_clean_json_close_reindex_archive_audit(tmp_path, capsys):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "t.csv").write_text("text,label\nabc,1\nabc,0\n")

    # wrap --json keeps stdout 100% valid JSON while sending child logs to stderr.
    rc, out, err = _run_cli([
        "wrap", "-C", str(tmp_path), "--exp", "sh", "--json", "--",
        sys.executable, "-c", 'print("noisy banner"); print("RESULT: score=0.95")',
    ], capsys)
    assert rc == 0
    assert "noisy banner" in err
    wrapped = json.loads(out)  # pure JSON, no prefix noise!
    assert wrapped["summary"]["score"] == 0.95 and wrapped["has_log"] is True

    # Close an incomplete run via CLI using `latest` selector.
    inc = Run("sh", {}, root=tmp_path / "runs", repo=tmp_path)
    inc.log({"score": 0.5}, step=1)
    rc, out, _ = _run_cli(["close", "-C", str(tmp_path), "latest", "--status", "partial", "--json"], capsys)
    assert rc == 0 and json.loads(out)["status"] == "partial"

    # Reindex & Archive.
    rc, out, _ = _run_cli(["reindex", "-C", str(tmp_path), "--json"], capsys)
    assert rc == 0 and json.loads(out)["indexed"] == 2
    rc, out, _ = _run_cli(["archive", "-C", str(tmp_path), inc.run_id, "--json"], capsys)
    assert rc == 0 and json.loads(out)["indexed"] == 1

    # Dataset hygiene audit via CLI.
    rc, out, _ = _run_cli(["audit", "-C", str(tmp_path), "data/t.csv", "--json"], capsys)
    assert rc == 0 and json.loads(out)["duplicates"]["label_conflicts"] == 1
