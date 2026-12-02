import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

import pytest

from evida import Run
from evida.board import Board
from evida.config import load
from evida.server import make_server


@pytest.fixture
def project(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    (tmp_path / "evida.toml").write_text(
        'title = "demo"\nlang = "ru"\ndoc_order = ["plan", "experiments"]\n'
        'prereg = ["docs/experiments", "docs/experiments.md"]\n'
        'summary_cols = ["val_acc", "best"]\n'
        'dirty_ignore = ["docs/"]\n'
        '[sync]\nlabel = "Pull"\ncommand = "echo synced"\n'
    )
    (tmp_path / "docs" / "plan.md").write_text("# The plan\n")
    (tmp_path / "docs" / "experiments.md").write_text("# Registry\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)

    with Run("grid", {"grid": {"lr": [0.1, 0.2], "seeds": [0, 1]}}, tags={"step": "S1.2"},
             root=tmp_path / "runs", repo=tmp_path, verdict="accepted") as run:
        for seed in (0, 1):
            run.log({"acc": 0.55 + 0.05 * seed}, lr=0.1, seed=seed, step=1)
        run.finish({
            "best": 0.6, "val_acc": 0.6,
            "per_class": {"cat": 0.55, "dog": 0.65},
            "cm": [[10, 2], [3, 15]],
        })
    (run.dir / "stdout.log").write_text("line1\nline2\n")

    with Run("grid", {"grid": {"lr": [0.1, 0.2], "seeds": [0, 1]}}, tags={"step": "S1.3"},
             root=tmp_path / "runs", repo=tmp_path, baseline=run.run_id, verdict="shipped") as run2:
        for seed in (0, 1):
            run2.log({"acc": 0.65 + 0.05 * seed}, lr=0.1, seed=seed, step=1)
        run2.finish({
            "best": 0.72, "val_acc": 0.72,
            "per_class": {"cat": 0.70, "dog": 0.74},
            "cm": [[12, 0], [2, 16]],
        })

    (tmp_path / "docs" / "experiments.md").write_text(
        f"# Registry\n\n## S1.1 · other\n\ntext\n\n## S1.2 · grid search\n\nprediction\n\n## S1.3 · cites {run.run_id}\n"
    )
    (tmp_path / "docs" / "experiments" / "S1.3_shipped.md").write_text(f"# S1.3 · Shipped\n\nRun: {run2.run_id}\n")
    (tmp_path / "secret.txt").write_text("nope")
    return tmp_path, run.run_id, run2.run_id


@pytest.fixture
def client(project):
    root, run_id, run2_id = project
    server = make_server(load(root), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def req(path, method="GET", body=None, headers=None):
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        r_obj = urllib.request.Request(base + path, data=data, method=method, headers=hdrs)
        with urllib.request.urlopen(r_obj) as r:
            raw = r.read()
            return json.loads(raw) if r.headers["Content-Type"].startswith("application/json") else raw

    yield req, run_id, run2_id
    server.shutdown()
    server.server_close()


def test_config_index_and_static(client):
    get, _, _ = client
    cfg = get("/api/config")
    assert cfg["title"] == "demo" and cfg["lang"] == "ru" and cfg["sync_label"] == "Pull" and cfg["has_docs"]
    assert cfg["summary_cols"] == ["val_acc", "best"]
    assert b"/static/app.js" in get("/")
    assert b"renderMarkdown" in get("/static/core.js")
    with pytest.raises(urllib.error.HTTPError) as e:
        get("/static/..%2Fserver.py")
    assert e.value.code == 404


def test_runs_summary_delta_filter_sort_and_live_endpoints(client):
    get, run_id, run2_id = client
    runs = get("/api/runs")
    assert {r["run_id"] for r in runs} == {run_id, run2_id}
    by_id = {r["run_id"]: r for r in runs}
    assert by_id[run_id]["summary"]["val_acc"] == 0.6
    assert by_id[run2_id]["delta"]["val_acc"] == pytest.approx(0.12)
    assert by_id[run2_id]["verdict"] == "shipped"

    # Filtering & sorting via query params.
    only_shipped = get("/api/runs?verdict=shipped")
    assert [r["run_id"] for r in only_shipped] == [run2_id]
    asc_sorted = get("/api/runs?sort=val_acc&asc=1")
    assert [r["run_id"] for r in asc_sorted] == [run_id, run2_id]

    detail = get(f"/api/run/{run_id}")
    assert detail["meta"]["dims"] == ["lr", "seed"]
    assert detail["preregistration"]["text"].startswith("## S1.3")
    assert detail["preregistration"]["file"] == "docs/experiments.md"
    assert len(get(f"/api/run/{run_id}/metrics")) == 2
    inc = get(f"/api/run/{run_id}/metrics?offset=1")
    assert inc["total"] == 2 and len(inc["rows"]) == 1
    log = get(f"/api/run/{run_id}/log")
    assert log["exists"] and "line2" in log["text"]
    assert get(f"/api/run/{run_id}/file/config.json")["text"].startswith("{")


def test_compare_scalars_ci_and_vectors(client):
    get, run_id, run2_id = client
    cmp = get(f"/api/compare?ids={run_id},{run2_id}")
    assert len(cmp["runs"]) == 2
    val_row = next(s for s in cmp["scalars"] if s["key"] == "summary.val_acc")
    assert val_row["deltas"][1] == pytest.approx(0.12)
    assert cmp["ci95"]["acc"]["delta"] == pytest.approx(0.10)
    assert cmp["ci95"]["acc"]["paired"] is True
    vecs = {v["key"]: v for v in cmp["vectors"]}
    assert vecs["per_class"]["kind"] == "map"
    cat_row = next(r for r in vecs["per_class"]["rows"] if r["label"] == "cat")
    assert cat_row["deltas"][1] == pytest.approx(0.15)
    assert vecs["cm"]["kind"] == "matrix"
    assert vecs["cm"]["diff"] == [[2, -2], [-1, 1]]


def test_prereg_directory_and_tag_fallback(project):
    root, run_id, run2_id = project
    board = Board(load(root))
    assert board.run(run2_id)["preregistration"]["file"] == "docs/experiments/S1.3_shipped.md"
    text = (root / "docs" / "experiments.md").read_text().replace(run_id, "something-else")
    (root / "docs" / "experiments.md").write_text(text)
    assert board.run(run_id)["preregistration"]["text"].startswith("## S1.2")


def test_docs_nested_and_non_utf8_safe(client, project):
    get, _, _ = client
    root, _, _ = project
    (root / "docs" / "experiments" / "bad_bytes.md").write_bytes(b"# Broken \xff\xfe title\n")
    docs = get("/api/docs")
    names = [d["name"] for d in docs]
    assert names[0] == "plan" and "experiments/S1.3_shipped" in names
    assert get("/api/doc/experiments/S1.3_shipped")["text"].startswith("# S1.3")
    assert "Broken" in get("/api/doc/experiments/bad_bytes")["text"]


def test_pid_liveness_and_legacy_flat_run(tmp_path):
    # Active PID stays "running" even if files are older than running_window_s.
    live = Run("exp", {}, root=tmp_path / "runs", repo=tmp_path)
    old = time.time() - 3600
    for p in live.dir.iterdir():
        if p.is_file():
            os.utime(p, (old, old))
    # Dead PID immediately becomes "incomplete" even if files were just touched.
    dead = Run("exp", {}, root=tmp_path / "runs", repo=tmp_path)
    meta = json.loads((dead.dir / "meta.json").read_text())
    meta["pid"] = 999_999_999
    (dead.dir / "meta.json").write_text(json.dumps(meta))
    # Legacy flat runs/<run_id>/ layout is also discovered.
    flat = tmp_path / "runs" / "20250101-000000_legacy"
    flat.mkdir()
    (flat / "meta.json").write_text(json.dumps({"run_id": flat.name, "experiment": "legacy", "started_at": "2025-01-01T00:00:00"}))
    (flat / "summary.json").write_text(json.dumps({"status": "ok", "elapsed_s": 5.0, "acc": 0.5}))

    by_id = {r["run_id"]: r for r in Board(load(tmp_path)).runs()}
    assert by_id[live.run_id]["status"] == "running"
    assert by_id[dead.run_id]["status"] == "incomplete"
    assert by_id[flat.name]["status"] == "ok" and by_id[flat.name]["summary"]["acc"] == 0.5


def test_reindex_and_archive_prevent_resurrection(project):
    root, run_id, run2_id = project
    board = Board(load(root))
    res = board.archive(run_id)
    assert res["indexed"] == 1
    assert [r["run_id"] for r in board.runs()] == [run2_id]
    reg_lines = [json.loads(l) for l in (root / "runs" / "registry.jsonl").read_text().splitlines() if l.strip()]
    assert [r["run_id"] for r in reg_lines] == [run2_id]


def test_provenance_audit(client, project):
    get, run_id, _ = client
    root, _, _ = project
    prov = get("/api/provenance")
    assert prov["ok"] is True and prov["cited_count"] == 2
    # Cite a non-existent run id -> provenance flags missing_run.
    p = root / "docs" / "experiments" / "ghost.md"
    p.write_text("# Ghost\nRun: 20260101-000000_ghost\n")
    prov2 = get("/api/provenance")
    assert prov2["ok"] is False
    assert any(it["run_id"] == "20260101-000000_ghost" and "missing_run" in it["problems"] for it in prov2["issues"])


@pytest.mark.parametrize("path", [
    "/api/run/..%2F..%2Fsecret.txt",
    "/api/run/{run}/file/..%2F..%2Fsecret.txt",
    "/api/run/{run}/file/../../secret.txt",
    "/api/doc/..%2Fsecret",
    "/api/doc/experiments/../../secret",
    "/api/run/nope",
])
def test_no_path_traversal(client, path):
    get, run_id, _ = client
    with pytest.raises(urllib.error.HTTPError) as e:
        get(path.format(run=run_id))
    assert e.value.code == 404


def test_csrf_protection_and_post_mutations(client):
    req, run_id, _ = client
    # Missing X-Evida header -> 403 Forbidden.
    with pytest.raises(urllib.error.HTTPError) as e:
        req("/api/sync", method="POST")
    assert e.value.code == 403
    # Mismatched Origin -> 403 Forbidden.
    with pytest.raises(urllib.error.HTTPError) as e:
        req("/api/sync", method="POST", headers={"X-Evida": "1", "Origin": "https://evil.example"})
    assert e.value.code == 403
    # Valid header -> works.
    res = req("/api/sync", method="POST", headers={"X-Evida": "1"})
    assert res["ok"] and "synced" in res["output"]
    # Verdict mutation via POST.
    upd = req(f"/api/run/{run_id}/verdict", method="POST",
              body={"verdict": "closed", "note": "superseded"}, headers={"X-Evida": "1"})
    assert upd["meta"]["verdict"] == "closed" and upd["meta"]["note"] == "superseded"


def test_defaults_without_config(tmp_path):
    cfg = load(tmp_path)
    assert cfg.title == tmp_path.name and cfg.runs == tmp_path / "runs"
    assert cfg.docs is None and cfg.sync_command is None and cfg.lang == "en"


def test_prereg_registry_has_prereg_file_sizes(client):
    get, run_id, run2_id = client
    reg = {p["file"]: p for p in get("/api/prereg")}
    shipped = reg["docs/experiments/S1.3_shipped.md"]
    assert shipped["doc_name"] == "experiments/S1.3_shipped" and shipped["title"] == "S1.3 · Shipped"
    assert [c["run_id"] for c in shipped["cited_runs"]] == [run2_id] and shipped["missing_runs"] == []
    assert all(r["has_prereg"] for r in get("/api/runs"))
    run = get(f"/api/run/{run2_id}")
    assert isinstance(run["files"], list) and run["file_sizes"]["summary.json"] > 0
    assert run["prereg_doc_name"] in ("experiments", "experiments/S1.3_shipped")


def test_docs_natural_sort_and_pinned_index(tmp_path):
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    (tmp_path / "evida.toml").write_text('doc_order = ["plan", "experiments/index", "experiments"]\n')
    (tmp_path / "docs" / "plan.md").write_text("# Plan\n")
    (tmp_path / "docs" / "experiments" / "index.md").write_text("# Experiment registry\n")
    for n in ("S10.1", "S2.2", "S1.1"):
        (tmp_path / "docs" / "experiments" / f"{n}.md").write_text(f"# {n}\n")
    b = Board(load(tmp_path))
    docs = b.docs()
    assert [d["name"] for d in docs] == ["plan", "experiments/index", "experiments/S1.1", "experiments/S2.2", "experiments/S10.1"]
    assert docs[1]["group"] == ""  # pinned in top-level group via doc_order
    assert b.prereg_registry()[0]["doc_name"] == "experiments/index"


def test_docs_bundle_and_download(client):
    get, _, _ = client
    bundle = get("/api/docs/all?group=experiments")
    assert bundle["group"] == "experiments" and bundle["count"] >= 1
    assert any(d["name"] == "experiments/S1.3_shipped" and "S1.3" in d["text"] for d in bundle["docs"])

    raw_one = get("/api/docs/download?name=experiments/S1.3_shipped")
    assert b"# S1.3" in raw_one
    raw_all = get("/api/docs/download?group=experiments")
    assert b"docs/experiments/S1.3_shipped.md" in raw_all

    with pytest.raises(urllib.error.HTTPError) as e:
        get("/api/docs/download?name=../../secret")
    assert e.value.code == 404
