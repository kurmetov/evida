"""Regenerate docs/screenshots/*.png from the synthetic demo project.

    uv run python examples/screenshots.py

Builds the demo (examples/make_demo.py) in a temp dir, serves both single-project
and multi-project Hub modes on free ports, and captures pages with headless Chrome.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).parent))
from make_demo import make  # noqa: E402

from evida import Run  # noqa: E402
from evida.config import load  # noqa: E402
from evida.hub import Hub  # noqa: E402
from evida.server import make_hub_server, make_server  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "docs" / "screenshots"
BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")


def shot(chrome: str, url: str, out: Path, height: int, width: int = 1440) -> None:
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run([
            chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={profile}",
            f"--window-size={width},{height}", "--force-device-scale-factor=1",
            "--virtual-time-budget=10000", f"--screenshot={out}", url,
        ], check=True, capture_output=True, timeout=120)
    print(f"  {out.name}")


def make_second_project(root: Path) -> None:
    (root / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
    (root / "evida.toml").write_text(
        'title = "llm-detector"\nsummary_cols = ["bal_acc", "lb"]\nprereg = ["docs/experiments"]\n'
    )
    with Run("lora_rank", {"model": "qwen-7b", "lora_r": 16}, root=root / "runs", repo=root,
             snapshot=False, verdict="shipped", note="r=16 wins on public LB") as r1:
        r1.finish({"bal_acc": 0.918, "lb": 0.904})
    with Run("focal_loss", {"loss": "focal", "gamma": 2.0}, root=root / "runs", repo=root,
             snapshot=False, baseline=r1.run_id, verdict="rejected", note="hurts minority class recall") as r2:
        r2.finish({"bal_acc": 0.881, "lb": 0.869})
    (root / "docs" / "experiments" / "R012_lora.md").write_text(f"# R012 · LoRA Rank 16\n\n**Run:** `{r1.run_id}`\n")


def main() -> None:
    chrome = next((b for b in map(shutil.which, BROWSERS) if b), None)
    if not chrome:
        raise SystemExit("needs Google Chrome or Chromium on PATH")
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        demo_dir = Path(tmp) / "vision-baselines"
        ids = make(demo_dir)
        second_dir = Path(tmp) / "llm-detector"
        make_second_project(second_dir)

        server = make_server(load(demo_dir), port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        runs = json.loads(urllib.request.urlopen(base + "api/runs").read())
        assert {r["run_id"] for r in runs} >= set(ids.values())

        hub = Hub(projects=[demo_dir, second_dir], use_registry=False)
        hub_srv = make_hub_server(hub, port=0)
        threading.Thread(target=hub_srv.serve_forever, daemon=True).start()
        hub_base = f"http://127.0.0.1:{hub_srv.server_address[1]}/"

        data = lambda p: quote(p, safe="")  # noqa: E731
        graph = ("?" + "&".join(["node=acc395", "color=is_fraud", "nodes=data/transactions/accounts.csv",
                                 "node_id=account_id"]))
        pages = [
            ("hub", hub_base, "", "#/hub", 460, 1440),
            ("hub-dark", hub_base, "?theme=dark", "#/hub", 460, 1440),
            ("runs", base, "", "#/runs", 480, 1600),
            ("run-overview", base, "", f"#/run/{ids['e2']}/overview", 1040, 1440),
            ("metrics-pivot", base, "", f"#/run/{ids['e2']}/metrics", 1120, 1440),
            ("metrics-curves", base, "", f"#/run/{ids['e1']}/metrics", 1680, 1440),
            ("compare", base, "", f"#/compare/{ids['e1']},{ids['e2']}", 1200, 1440),
            ("data-columns", base, "", f"#/data/{data('data/tables/train_labels.jsonl')}/columns", 980, 1440),
            ("data-audit", base, "", f"#/data/{data('data/tables/train_labels.jsonl')}/audit", 500, 1440),
            ("data-graph", base, graph, f"#/data/{data('data/transactions/transfers.csv')}/graph", 1620, 1440),
            ("docs", base, "", "#/docs/experiments/E1_lr_sweep", 460, 1440),
            ("runs-dark", base, "?theme=dark", "#/runs", 480, 1600),
            ("data-graph-dark", base, graph + "&theme=dark", f"#/data/{data('data/transactions/transfers.csv')}/graph", 1620, 1440),
        ]
        print(f"writing {OUT}")
        for name, root_url, query, frag, h, w in pages:
            shot(chrome, root_url + query + frag, OUT / f"{name}.png", h, w)
        server.shutdown()
        hub_srv.shutdown()


if __name__ == "__main__":
    main()
