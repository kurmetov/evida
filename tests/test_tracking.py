import json
import os
import subprocess
import sys
import tarfile

import pytest

from evida import Run, record_run, wrap_command


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "train.py").write_text("print('hi')\n")
    (tmp_path / ".gitignore").write_text("data/\nruns/**/artifacts/\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_run_writes_record(repo):
    with Run("exp", {"lr": 0.1, "grid": {"lr": [0.1], "seeds": [0]}}, tags={"step": "S1"}, repo=repo) as run:
        run.log({"loss": 0.5}, step=1, lr=0.003)
        run.finish({"best": 0.5})
    assert run.dir.parent == repo / "runs" / "exp"
    assert json.loads((run.dir / "config.json").read_text())["lr"] == 0.1
    meta = json.loads((run.dir / "meta.json").read_text())
    assert meta["git_dirty"] is False and meta["format"] == 1
    assert meta["pid"] == os.getpid()
    assert meta["dims"] == ["lr", "seed"]
    assert meta["context_keys"] == ["lr"]  # float hyperparam logged via context
    assert not (run.dir / "code_snapshot.tar.gz").exists()
    assert json.loads((run.dir / "summary.json").read_text())["best"] == 0.5
    assert json.loads((run.dir / "metrics.jsonl").read_text().splitlines()[0])["step"] == 1
    reg = [json.loads(l) for l in (repo / "runs" / "registry.jsonl").read_text().splitlines()]
    assert len(reg) == 1 and reg[0]["status"] == "ok" and reg[0]["summary"]["best"] == 0.5


def test_previous_run_does_not_mark_next_run_dirty(repo):
    # Tracked runs/registry.jsonl modified by Run 1 must NOT make Run 2 git_dirty.
    with Run("exp", {}, repo=repo) as r1:
        r1.finish({"acc": 0.8})
    _git(repo, "add", "runs")
    _git(repo, "commit", "-qm", "commit run 1")
    with Run("exp", {}, repo=repo) as r2:
        r2.finish({"acc": 0.85})
    meta2 = json.loads((r2.dir / "meta.json").read_text())
    assert meta2["git_dirty"] is False
    # Now registry.jsonl is modified in tracked git state — Run 3 must still be clean!
    with Run("exp", {}, repo=repo) as r3:
        r3.finish({"acc": 0.9})
    meta3 = json.loads((r3.dir / "meta.json").read_text())
    assert meta3["git_dirty"] is False
    assert not (r3.dir / "git.diff").exists()


def test_dirty_tree_untracked_default_and_all_snapshot(repo, capsys):
    (repo / "train.py").write_text("print('changed')\n")
    (repo / "new_module.py").write_text("x = 1\n")
    (repo / "data").mkdir()
    (repo / "data" / "big.bin").write_bytes(b"0" * 10)
    with Run("exp", {}, repo=repo) as run:
        pass
    err = capsys.readouterr().err
    assert "git_dirty=True" in err and "train.py" in err
    meta = json.loads((run.dir / "meta.json").read_text())
    assert meta["git_dirty"] is True
    assert "changed" in (run.dir / "git.diff").read_text()
    # Default snapshot="untracked": only untracked code is archived (tracked diff is in git.diff).
    with tarfile.open(run.dir / "code_snapshot.tar.gz") as tar:
        names = set(tar.getnames())
    assert names == {"new_module.py"}
    # Explicit snapshot="all" archives both tracked and untracked (excluding ignored data/ & runs/).
    with Run("exp_all", {}, repo=repo, snapshot="all", warn_dirty=False) as run_all:
        pass
    with tarfile.open(run_all.dir / "code_snapshot.tar.gz") as tar:
        all_names = set(tar.getnames())
    assert {"train.py", "new_module.py"} <= all_names
    assert not any(n.startswith(("data", "runs")) for n in all_names)


def test_dirty_ignore_and_require_clean(repo):
    (repo / "evida.toml").write_text('dirty_ignore = ["thesis/", "docs/"]\n')
    _git(repo, "add", "evida.toml")
    _git(repo, "commit", "-qm", "config")
    (repo / "thesis").mkdir()
    (repo / "thesis" / "report.pdf").write_bytes(b"%PDF")
    # Ignored non-code file must NOT trigger git_dirty or require_clean.
    with Run("exp", {}, repo=repo, require_clean=True) as run:
        pass
    assert json.loads((run.dir / "meta.json").read_text())["git_dirty"] is False
    # Editing actual code MUST trigger require_clean before creating a run folder.
    (repo / "train.py").write_text("print('dirty')\n")
    before = list((repo / "runs" / "exp").iterdir())
    with pytest.raises(RuntimeError, match="train.py"):
        Run("exp", {}, repo=repo, require_clean=True)
    assert list((repo / "runs" / "exp").iterdir()) == before


def test_evida_root_env_override(repo, tmp_path, monkeypatch):
    alt = tmp_path / "alt_runs"
    monkeypatch.setenv("EVIDA_ROOT", str(alt))
    with Run("smoke", {}, repo=repo) as run:
        run.finish({"ok": 1})
    assert run.dir.parent == alt / "smoke"
    assert not (repo / "runs").exists()


def test_snapshot_can_be_limited_or_disabled(repo):
    (repo / "a.py").write_text("a\n")
    (repo / "b.py").write_text("b\n")
    with Run("exp", {}, repo=repo, snapshot=["a.py"], warn_dirty=False) as run:
        pass
    with tarfile.open(run.dir / "code_snapshot.tar.gz") as tar:
        assert tar.getnames() == ["a.py"]
    with Run("exp2", {}, repo=repo, snapshot=False, warn_dirty=False) as run2:
        pass
    assert not (run2.dir / "code_snapshot.tar.gz").exists()


def test_finalize_incomplete_run_and_log_sys(tmp_path):
    run = Run("long", {}, root=tmp_path / "r", repo=tmp_path)
    run.log({"val_acc": 0.77}, step=1)
    sys_stats = run.log_sys(step=1)
    assert "sys_ram_mb" in sys_stats and sys_stats["sys_ram_mb"] > 0
    run.heartbeat()
    assert (run.dir / ".heartbeat").is_file()
    assert not (run.dir / "summary.json").exists()
    rec = Run.finalize(run.dir, status="partial", verdict="closed", note="stopped early")
    assert rec["status"] == "partial" and rec["verdict"] == "closed"
    assert json.loads((run.dir / "summary.json").read_text())["val_acc"] == 0.77


def test_wrap_command_and_record_run(tmp_path):
    script = (
        'import json; '
        'print("starting"); '
        'print(json.dumps({"step": 1, "loss": 0.42})); '
        'print("RESULT: val_acc=0.912 lb=0.885")'
    )
    run, rc = wrap_command("wrapped", [sys.executable, "-c", script], root=tmp_path / "r", repo=tmp_path)
    assert rc == 0
    assert "starting" in (run.dir / "stdout.log").read_text()
    summary = json.loads((run.dir / "summary.json").read_text())
    assert summary["status"] == "ok" and summary["val_acc"] == 0.912 and summary["lb"] == 0.885
    assert len((run.dir / "metrics.jsonl").read_text().splitlines()) == 2

    rec = record_run("post", {"bal_acc": 0.93}, baseline=run.run_id, verdict="accepted",
                     root=tmp_path / "r", repo=tmp_path)
    assert json.loads((rec.dir / "meta.json").read_text())["baseline"] == run.run_id


def test_failed_run_is_recorded(tmp_path):
    with pytest.raises(RuntimeError):
        with Run("exp", {}, root=tmp_path / "r", repo=tmp_path):
            raise RuntimeError("boom")
    reg = json.loads((tmp_path / "r" / "registry.jsonl").read_text())
    assert reg["status"] == "failed"


def test_numpy_values_are_serialized(tmp_path):
    np = pytest.importorskip("numpy")
    with Run("exp", {"a": np.float32(1.5)}, root=tmp_path / "r", repo=tmp_path) as run:
        run.log({"m": np.float64(0.25), "v": np.arange(3)})
    row = json.loads((run.dir / "metrics.jsonl").read_text())
    assert row["m"] == 0.25 and row["v"] == [0, 1, 2]


def test_runs_started_in_the_same_second_get_unique_ids(tmp_path):
    ids = []
    for _ in range(3):
        with Run("exp", {}, root=tmp_path / "r", repo=tmp_path) as run:
            ids.append(run.run_id)
    assert len(set(ids)) == 3
