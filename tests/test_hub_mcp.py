import io
import json
import threading
import urllib.error
import urllib.request

import pytest

from evida import Run
from evida.cli import main
from evida.hub import Hub, add_scan_root, register_project, unregister_project
from evida.mcp import MCPServer
from evida.server import make_hub_server


@pytest.fixture
def two_projects(tmp_path, monkeypatch):
    reg = tmp_path / "hub_projects.toml"
    monkeypatch.setenv("EVIDA_HUB_CONFIG", str(reg))

    # Project A: NLP research with a shipped LoRA run + experiment doc.
    pa = tmp_path / "workspace" / "llm_detect"
    (pa / "docs" / "experiments").mkdir(parents=True)
    (pa / "evida.toml").write_text('title = "LLM Detector"\nsummary_cols = ["bal_acc"]\nprereg = ["docs/experiments"]\n')
    with Run("lora_sweep", {"lr": 3e-4, "lora_rank": 16}, root=pa / "runs", repo=pa,
             verdict="shipped", note="LoRA r=16 beats full FT") as r_a:
        r_a.finish({"bal_acc": 0.914})
    (pa / "docs" / "experiments" / "E1_lora.md").write_text(f"# E1 · LoRA Rank Sweep\n\nTesting focal loss and LoRA.\n\n**Run:** `{r_a.run_id}`\n")

    # Project B: Vision research with an active running job + rejected focal loss run.
    pb = tmp_path / "workspace" / "vision_cls"
    (pb / "docs").mkdir(parents=True)
    (pb / "evida.toml").write_text('title = "Vision Cls"\nsummary_cols = ["val_acc"]\n')
    with Run("loss_ablation", {"loss": "focal", "gamma": 2.0}, root=pb / "runs", repo=pb,
             verdict="rejected", note="focal loss hurt calibration") as r_b:
        r_b.finish({"val_acc": 0.812})
    live = Run("mixup_run", {"aug": "mixup"}, root=pb / "runs", repo=pb)
    live.log({"val_acc": 0.85}, step=1)

    register_project(pa, reg)
    register_project(pb, reg)
    return tmp_path, reg, pa, pb, r_a.run_id, r_b.run_id, live.run_id


def test_hub_cards_and_cross_project_search(two_projects):
    tmp_path, reg, pa, pb, r_a, r_b, live_id = two_projects
    hub = Hub(config_path=reg)
    cards = hub.projects()
    assert len(cards) == 2
    # Project with active running job sorts first!
    assert cards[0]["slug"] == "vision_cls" and cards[0]["running"] == 1
    assert cards[1]["slug"] == "llm_detect" and cards[1]["best_value"] == pytest.approx(0.914)
    assert cards[1]["verdicts"] == {"shipped": 1}

    # Cross-project search finds focal loss in BOTH project B runs and project A docs!
    hits = hub.search("focal")
    assert any(r["project"] == "vision_cls" and r["run_id"] == r_b for r in hits["runs"])
    assert any(d["project"] == "llm_detect" and "focal" in d["snippet"].lower() for d in hits["docs"])

    # Verdict filter across all projects.
    rejected = hub.search("", verdict="rejected")
    assert [r["run_id"] for r in rejected["runs"]] == [r_b]


def test_hub_scan_root_discovery_and_cli(tmp_path, monkeypatch, capsys):
    reg = tmp_path / "projects.toml"
    monkeypatch.setenv("EVIDA_HUB_CONFIG", str(reg))
    root = tmp_path / "study"
    p1 = root / "proj_one"
    p1.mkdir(parents=True)
    (p1 / "evida.toml").write_text('title = "Proj One"\n')
    with Run("exp", {"lr": 1e-3}, root=p1 / "runs", repo=p1) as r:
        r.finish({"acc": 0.9})

    def run_cli(argv):
        main(argv)
        return capsys.readouterr().out

    out = run_cli(["hub", "scan", str(root), "--json"])
    assert len(json.loads(out)["projects"]) == 1

    out = run_cli(["hub", "ls", "--json"])
    assert json.loads(out)[0]["slug"] == "proj_one"

    out = run_cli(["hub", "search", "exp", "--json"])
    assert json.loads(out)["runs"][0]["run_id"] == r.run_id

    # Explicit add & remove.
    p2 = tmp_path / "other"
    p2.mkdir()
    run_cli(["hub", "add", str(p2), "--json"])
    assert len(Hub(config_path=reg).slugs()) == 2
    assert unregister_project("other", reg) is True
    assert len(Hub(config_path=reg).slugs()) == 1


def test_hub_http_server_routes_and_csrf(two_projects):
    tmp_path, reg, pa, pb, r_a, r_b, _ = two_projects
    hub = Hub(config_path=reg)
    server = make_hub_server(hub, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def req(path, method="GET", body=None, headers=None):
        hdrs = dict(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            hdrs.setdefault("Content-Type", "application/json")
        r = urllib.request.Request(base + path, data=data, method=method, headers=hdrs)
        with urllib.request.urlopen(r) as resp:
            return json.loads(resp.read())

    try:
        assert req("/api/config")["mode"] == "hub"
        assert len(req("/api/hub/projects")) == 2
        assert len(req("/api/hub/search?q=focal")["runs"]) == 1
        # Project-scoped board routes work seamlessly under /p/<slug>/api/...
        runs_a = req("/p/llm_detect/api/runs")
        assert [r["run_id"] for r in runs_a] == [r_a]
        assert req("/p/llm_detect/api/config")["title"] == "LLM Detector"
        # Unknown project slug -> 404.
        with pytest.raises(urllib.error.HTTPError) as e:
            req("/p/unknown/api/runs")
        assert e.value.code == 404
        # CSRF enforced on hub POST & project POST.
        with pytest.raises(urllib.error.HTTPError) as e:
            req(f"/p/llm_detect/api/run/{r_a}/verdict", method="POST", body={"verdict": "accepted"})
        assert e.value.code == 403
        upd = req(
            f"/p/llm_detect/api/run/{r_a}/verdict",
            method="POST",
            body={"verdict": "accepted", "note": "updated via hub"},
            headers={"X-Evida": "1"},
        )
        assert upd["meta"]["note"] == "updated via hub"
        # Add a third project via Hub API.
        p3 = tmp_path / "third"
        p3.mkdir()
        card = req("/api/hub/projects", method="POST", body={"path": str(p3)}, headers={"X-Evida": "1"})
        assert card["slug"] == "third"
    finally:
        server.shutdown()
        server.server_close()


def test_mcp_stdio_protocol_and_tools(two_projects):
    _, reg, pa, pb, r_a, r_b, _ = two_projects
    mcp = MCPServer(Hub(config_path=reg))

    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hub_projects", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "hub_search", "arguments": {"query": "focal"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "brief", "arguments": {"project": "llm_detect"}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "show_run", "arguments": {"project": "llm_detect", "run": "best:bal_acc"}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "find_dup", "arguments": {"project": "llm_detect", "config": {"lora_rank": 16}}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "show_run", "arguments": {"project": "nope", "run": "latest"}}},
    ]
    inp = io.StringIO("\n".join(json.dumps(m) for m in messages) + "\n")
    out = io.StringIO()
    mcp.serve_stdio(stdin=inp, stdout=out)

    resps = {r["id"]: r for r in (json.loads(l) for l in out.getvalue().splitlines() if l.strip())}
    assert resps[1]["result"]["serverInfo"]["name"] == "evida"
    tool_names = {t["name"] for t in resps[2]["result"]["tools"]}
    assert {"hub_projects", "hub_search", "brief", "show_run", "diff_runs", "find_dup", "set_verdict", "audit"} <= tool_names

    projects = json.loads(resps[3]["result"]["content"][0]["text"])
    assert len(projects) == 2

    search = json.loads(resps[4]["result"]["content"][0]["text"])
    assert any(r["run_id"] == r_b for r in search["runs"])

    brief = json.loads(resps[5]["result"]["content"][0]["text"])
    assert brief["best"][0]["run_id"] == r_a

    shown = json.loads(resps[6]["result"]["content"][0]["text"])
    assert shown["run_id"] == r_a

    dups = json.loads(resps[7]["result"]["content"][0]["text"])
    assert [d["run_id"] for d in dups] == [r_a]

    # Unknown project returns clean MCP tool error (isError: true).
    assert resps[8]["result"]["isError"] is True


def test_hub_overview_remove_search_totals_and_smart_metric(two_projects, tmp_path):
    _, reg, pa, pb, r_a, r_b, _ = two_projects
    hub = Hub(config_path=reg)
    ov = hub.overview()
    exp = {(e["project"], e["experiment"]): e for e in ov["experiments"]}
    lora = exp[("llm_detect", "lora_sweep")]
    assert lora["best_run_id"] == r_a and lora["has_prereg"] and lora["ok"] == 1
    assert ov["experiments"][0]["running"] > 0  # running experiments first
    d = next(d for d in ov["docs"] if d["name"] == "experiments/E1_lora")
    assert d["is_prereg"] and d["cited_runs"] == 1 and d["cited_statuses"] == {"ok": 1}

    # search totals are not truncated by the limit
    s = hub.search("", limit=1)
    assert len(s["runs"]) == 1 and s["total_runs"] == 3

    # card extras + smart primary metric (junk skipped, loss minimised)
    cards = {c["slug"]: c for c in hub.projects()}
    assert cards["vision_cls"]["partial"] == 0 and cards["vision_cls"]["n_experiments"] == 2
    pc = tmp_path / "workspace" / "metrics_proj"
    with Run("m", {}, root=pc / "runs", repo=pc) as r1:
        r1.finish({"elapsed_s": 1.0, "loss": 0.9})
    with Run("m", {}, root=pc / "runs", repo=pc) as r2:
        r2.finish({"elapsed_s": 2.0, "loss": 0.3})
    register_project(pc, reg)
    h2 = Hub(config_path=reg)
    card = next(c for c in h2.projects() if c["slug"] == "metrics_proj")
    assert card["primary_metric"] == "loss" and card["best_value"] == pytest.approx(0.3)
    assert card["best_run_id"] == r2.run_id

    # remove_project: registry entries go, unknown ones report False
    assert h2.remove_project("metrics_proj") is True
    assert "metrics_proj" not in h2.slugs()
    assert h2.remove_project("nope") is False


def test_hub_http_overview_and_remove(two_projects):
    _, reg, pa, pb, *_ = two_projects
    server = make_hub_server(Hub(config_path=reg), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def req(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(base + path, data=data, method="POST" if body is not None else "GET",
                                   headers={"X-Evida": "1", "Content-Type": "application/json"})
        with urllib.request.urlopen(r) as resp:
            return json.loads(resp.read())

    try:
        assert {e["project"] for e in req("/api/hub/overview")["experiments"]} == {"llm_detect", "vision_cls"}
        assert req("/p/llm_detect/api/prereg")[0]["cited_runs"]
        assert req("/api/hub/projects/remove", {"path": str(pb)}) == {"removed": True}
        assert [c["slug"] for c in req("/api/hub/projects")] == ["llm_detect"]
        with pytest.raises(urllib.error.HTTPError) as e:
            req("/api/hub/projects/remove", {"path": str(pb)})
        assert e.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
