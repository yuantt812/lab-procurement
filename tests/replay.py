"""Compare 12 independently generated marks against the upstream emitter and our actual WS route."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.TemporaryDirectory()
os.environ.update(DATA_DIR=TMP.name, DB_PROVIDER="portable", RULE_PROVIDER="local")
from fastapi.testclient import TestClient
from lab.server import app
from lab import runtime

COMMIT = "8263e95444fd7113557d299d8aa826f7011b1b12"
SHAS = {
    "monitor": "67ba082a9e5016d3ccd47de3539b11d60acdc7a1e2e0f128f6a32b00e86d234f",
    "context": "2a64733a7f978f6e831db2c08a5990ccb65044fe4083d5936756274ed51c8040",
}
MARKS = [f"M{i:02}" for i in range(1, 13)]


def upstream():
    folder = Path(TMP.name) / "source"
    (folder / "app/api").mkdir(parents=True)
    for module, expected in SHAS.items():
        rel = "app/api/" + module + ".py"
        checkout = os.getenv("UPSTREAM_DIR")
        raw = (
            (Path(checkout) / rel).read_bytes()
            if checkout
            else urllib.request.urlopen(
                f"https://raw.githubusercontent.com/didilili/deepsearch-agents/{COMMIT}/{rel}",
                timeout=20,
            ).read()
        )
        assert hashlib.sha256(raw).hexdigest() == expected
        (folder / rel).write_bytes(raw)
    sys.path.insert(0, str(folder))
    from app.api.monitor import ConnectionManager

    class Client:
        def __init__(self):
            self.items = []

        async def accept(self):
            pass

        async def send_json(self, item):
            self.items.append(item["mark"])

    async def experiment():
        manager = ConnectionManager()
        a, b = Client(), Client()
        await manager.connect(a, "research")
        for m in MARKS[:3]:
            await manager.send_to_thread({"mark": m}, "research")
        manager.disconnect(a, "research")
        for m in MARKS[3:8]:
            await manager.send_to_thread({"mark": m}, "research")
        await manager.connect(b, "research")
        for m in MARKS[8:]:
            await manager.send_to_thread({"mark": m}, "research")
        return a.items + b.items

    return asyncio.run(experiment())


def revised():
    with TestClient(app) as client:
        thread = client.post("/api/sessions").json()["thread_id"]
        rid = runtime.new_run(thread, "回放对照")
        url = f"/ws/{thread}/{rid}"

        def write(m):
            kind = "task_result" if m == MARKS[-1] else "probe"
            runtime.append(
                rid, kind, {"mark": m, "state": "done"} if kind == "task_result" else {"mark": m}
            )

        with client.websocket_connect(url) as ws:
            for m in MARKS[:3]:
                write(m)
            seen = [ws.receive_json() for _ in MARKS[:3]]
        for m in MARKS[3:8]:
            write(m)
        with client.websocket_connect(url + "?after=3") as ws:
            seen.append(ws.receive_json())
            for m in MARKS[8:]:
                write(m)
            seen.extend(ws.receive_json() for _ in range(8))
        with client.websocket_connect(url + "?after=8") as tail:
            closed = [tail.receive_json()["mark"] for _ in range(4)]
        assert [e["seq"] for e in seen] == list(range(1, 13))
        assert closed == MARKS[8:]
        return [e["mark"] for e in seen], closed


if __name__ == "__main__":
    before = upstream()
    after, tail = revised()
    assert before == MARKS[:3] + MARKS[8:] and after == MARKS
    out = Path(os.getenv("EVIDENCE_DIR", ROOT / "var" / "retest" / "replay"))
    out.mkdir(parents=True, exist_ok=True)
    result = {
        "commit": COMMIT,
        "emitted": MARKS,
        "baseline_received": before,
        "missing_in_baseline": [m for m in MARKS if m not in before],
        "revised_received": after,
        "terminal_reconnect_after_8": tail,
        "passed": True,
    }
    (out / "replay.json").write_text(json.dumps(result, indent=2) + "\n")
    print("原版", len(before), "改动版", len(after), "结束后补发", len(tail))
