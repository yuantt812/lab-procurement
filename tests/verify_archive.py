"""Offline integrity and business checks on the shipped browser evidence.

No API credentials are read. This checks agreement among the archived artifacts,
not the authenticity or future availability of an external service.
"""

import argparse
import csv
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lab import policy  # noqa: E402

BASE = ROOT / "evidence"
RUNS = ["T1", "T2", "T3", "T4", "T5", "T6", "T7b-1", "T7b-2", "T8"]


def load(folder, filename):
    return json.loads((folder / filename).read_text(encoding="utf-8"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_source():
    """Compare this checkout with the code exercised by the clean installation."""
    record = load(BASE, "reproduction.json")
    paths = {
        Path(name)
        for name in (".gitignore", ".env.example", "requirements.lock", "启动演示.command")
    }
    for name in ("lab", "static", "tests", "data", "deployment"):
        for file in (ROOT / name).rglob("*"):
            path = file.relative_to(ROOT)
            if (
                file.is_file()
                and file.suffix != ".pyc"
                and not any(part.startswith(".") or part == "__pycache__" for part in path.parts)
            ):
                paths.add(path)
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.as_posix()):
        digest.update(path.as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256((ROOT / path).read_bytes()).digest())
    assert digest.hexdigest() == record["source_tree_sha256"], "源码与解压复跑时的版本不同"
    assert [item["id"] for item in record["runs"] if item["passed"]] == RUNS[:-1]
    assert record["ui_checks"]["passed"] and not record["ui_checks"]["errors"]
    scenarios = load(BASE, "checks/boundaries.json")
    assert [x["roles"] for x in scenarios[:4]] == [["ledger"], ["ledger"], ["web"], []]
    assert [x["extension"] for x in scenarios[4:]] == ["txt", "TXT", "Txt"]
    for row in scenarios:
        if row["extension"]:
            assert row["cursors"] == [0, 8] and row["files"] == 1 and row["finance_http"] == 200
            assert row["roles"] == ["ledger", "rules", "web"]
        else:
            assert row["files"] == 0 and row["finance_http"] == 409
        assert row["passed"]
    print("源码与便携环境复跑版本一致。")


def verify_files(folder, events):
    """Check each read against the latest write, and all final bytes on disk."""
    writes = {}
    for event in events:
        if event["event"] not in ("file_write", "file_read"):
            continue
        area, name = key = event["area"], event["name"]
        assert area in ("input", "work", "output") and Path(name).name == name
        if event["event"] == "file_read":
            assert writes[key] == event["sha256"], key
        else:
            writes[key] = event["sha256"]
    for (area, name), checksum in writes.items():
        path = folder / "work" / name if area == "work" else folder / name
        assert sha(path.read_bytes()) == checksum, path
    assert {p.name for p in (folder / "work").iterdir()} == {
        name for area, name in writes if area == "work"
    }
    return writes


def verify_limit(name):
    folder = BASE / name
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    limited = next(e for e in events if e["event"] == "rate_limited")
    assert limited["source"] == "tavily" and limited["retry_after"] == 600
    assert {"mysql", "ragflow"} <= {e.get("source") for e in events[: limited["seq"] - 1]}
    assert not any(e.get("name") == "allocation.json" for e in events)
    output = next(e for e in events if e.get("area") == "output" and e["event"] == "file_write")
    body = (folder / "LAB-001-采购核验.md").read_bytes()
    assert output["sha256"] == sha(body)
    assert "待核验" in body.decode() and "待核验" in events[-1]["answer"]
    assert load(folder, "finance-error.json")["status"] == 409
    return limited


def verify_run(name):
    folder = BASE / name
    meta = load(folder, "result.json")
    events = [json.loads(s) for s in (folder / "events.jsonl").read_text().splitlines()]
    assert meta["id"] == name and meta["passed"] and meta["state"] == "done", name
    assert [e["seq"] for e in events] == list(range(1, meta["events"] + 1))
    assert all(
        e["run_id"] == meta["run_id"] and e["thread_id"] == meta["thread_id"] for e in events
    )
    assert events[-1]["event"] == "task_result" and events[-1]["answer"] == meta["answer"]
    assert (
        next(e for e in events if e["event"] == "session_created")["providers"] == meta["providers"]
    )
    assistants = [e for e in events if e["event"] == "assistant_call"]
    tools = [e for e in events if e["event"] == "tool_start"]
    assert len(assistants) == meta["assistants"] and len(tools) == meta["tools"]
    roles = {e["name"] for e in assistants}
    assert roles == {"T1": {"web"}, "T2": {"ledger"}}.get(name, {"ledger", "rules", "web"})
    calls = {e["call_id"] for e in assistants + tools}
    assert calls == {e["call_id"] for e in events if e["event"] == "call_end"}
    assert all(e.get("parent_id") in calls | {"root"} for e in events)
    models = [e for e in events if e["event"] == "model_choice"]
    assert models and all(e["model"] == "deepseek-flash" for e in models)
    sources = [e for e in events if e["event"] == "source_result"]
    expected = {"ledger": "mysql", "rules": "ragflow", "web": "tavily"}
    assert {e["source"] for e in sources} == {expected[r] for r in roles}
    fresh = {e["request_id"] for e in sources if e.get("operation") in ("search", "extract")}
    cache = [e for e in sources if e.get("operation") == "cache_hit"]
    assert all(fresh)
    if name in ("T1", "T3"):
        assert any(e.get("operation") == "search" for e in sources) and not cache
    if "web" in roles:
        assert fresh or cache
    for hit in cache:
        assert 0 <= hit["ts"] - hit["captured_at"] < hit["ttl"] + 1
    if "rules" in roles:
        binding = next(e for e in sources if e.get("operation") == "list_assistants")
        hit = [e for e in sources if e.get("operation") == "retrieval"][-1]
        assert binding["bound"] and binding["seq"] < hit["seq"]
        for key in ("assistant_sha256", "dataset_sha256"):
            assert hit[key] == binding[key]
        if name not in ("T6", "T8"):
            assert hit["clauses"] == list(policy.V1) and not hit["missing"] and not hit["conflicts"]
    writes = verify_files(folder, events)
    assert len(meta["files"]) == (0 if name in ("T1", "T2") else 1)
    for file in meta["files"]:
        body = (folder / file["name"]).read_bytes()
        assert len(body) == file["bytes"]
        assert sha(body) == file["sha256"] == writes[("output", file["name"])]
        if cache:
            assert "复用 Tavily" in body.decode()
    if "web" in roles:
        for sku, ports in [("P2425H", ["HDMI", "DP", "VGA"]), ("E2425H", ["DP", "VGA"])]:
            row = load(folder, f"work/{sku}.json")
            assert row["sku"] == sku and row["ports"] == ports and row["provider"] == "tavily"
            assert row["url"].startswith("https://www.dell.com/") and row["excerpt"]
            assert row["url"] in (body.decode() if meta["files"] else meta["answer"])
            assert bool(row.get("cached_at")) == bool(cache)
    if name in ("T3", "T8"):
        recorded = load(BASE, "ragflow.json")["cases"][name]
        assert recorded["document"]["chunk_count"] == 1 and recorded["document"]["progress"] == 1
        assert recorded["bound"] and recorded["dataset_sha256"] == hit["dataset_sha256"]
        assert recorded["assistant_sha256"] == hit["assistant_sha256"]
        chunk = recorded["chunk"]
        assert recorded["document"]["id"] == chunk["document_id"]
        clauses = load(folder, "work/rules.json")
        check = load(folder, "work/policy-check.json")
        missing, conflicts = policy.assess("V1", clauses, "ragflow")
        assert not missing and check["conflicts"] == conflicts
        assert check["accepted"] == (name == "T3")
        assert [row["ref"] for row in clauses.values()] == hit["refs"]
        for code, row in clauses.items():
            assert row["ref"] in body.decode()
            assert row["ref"] == f"{chunk['document_id']}/{chunk['id']}#{code}"
            assert row["chunk_sha256"] == sha(chunk["content"].encode())
            assert row["text"] in chunk["content"]
            assert policy.fingerprint(row["text"]) == check["clauses"][code]["sha256"]
    if name in ("T6", "T8"):
        assert meta["finance_http"] == 409 and ("work", "allocation.json") not in writes
        assert "待核验" in meta["answer"] and "12,082.00" not in meta["answer"]
    if name in ("T3", "T4", "T5", "T7b-1", "T7b-2"):
        plan = load(folder, "work/allocation.json")
        target = {"T4": (19, 943300), "T5": (22, 1208200)}.get(name, (22, 1208200))
        assert (plan["served"], plan["total"]) == target and plan["demand"] == 22
        assert plan["budget"] == (1200000 if name == "T5" else 1230000)
        assert plan["balance"] == plan["budget"] - plan["total"]
        assert (
            plan["policy"] == load(folder, "work/policy-check.json") and plan["policy"]["accepted"]
        )
    if name == "T3":
        assert (
            meta["finance_http"] == 200
            and sha((folder / "finance.csv").read_bytes()) == meta["finance_sha256"]
        )
        with (folder / "finance.csv").open(encoding="utf-8-sig", newline="") as source:
            total = Decimal(0)
            for row in csv.DictReader(source):
                assert row["核验运行号"] == meta["run_id"]
                amount = Decimal(row["含税单价（元）"]) * int(row["数量"])
                assert amount == Decimal(row["行金额（元）"])
                total += amount
            assert total * 100 == plan["total"]
    if name == "T8":
        assert len(conflicts) == 1 and conflicts[0].startswith("R04 ")
    print(
        name,
        len(events),
        "events",
        len(tools),
        "tools",
        "Tavily live" if fresh else "Tavily cache" if cache else "no web request",
    )
    return meta, fresh, cache


def verify():
    if not __debug__:
        raise SystemExit("请使用未启用 -O 的 Python 运行证据核对。")
    results = [verify_run(name) for name in RUNS]
    assert [m for m, _, _ in results] == load(BASE, "browser-results.json")
    all_requests = set().union(*(ids for _, ids, _ in results))
    for _, _, hits in results:
        for hit in hits:
            assert {r["id"] for r in hit["requests"]} <= all_requests
    assert len({m["thread_id"] for m, _, _ in results}) == len(RUNS)
    assert len({m["run_id"] for m, _, _ in results}) == len(RUNS)
    first, second = map(verify_limit, ("rate-limit-first", "rate-limit"))
    assert second["ts"] >= first["ts"] + first["retry_after"]
    for name, own, other in [("T7b-1", "A区-17", "B区-42"), ("T7b-2", "B区-42", "A区-17")]:
        text = (BASE / name / "LAB-001-采购核验.md").read_text()
        assert own in text and other not in text
    a, b = (BASE / case / "work" for case in ("T3", "T8"))
    assert load(a.parent, "result.json")["question"] == load(b.parent, "result.json")["question"]
    cases = load(BASE, "ragflow.json")["cases"]
    for field in ("dataset_sha256", "assistant_sha256"):
        assert cases["T3"][field] != cases["T8"][field]
    assert (a / "ledger.csv").read_bytes() == (b / "ledger.csv").read_bytes()
    for sku in ("P2425H", "E2425H"):
        assert load(a, sku + ".json")["ports"] == load(b, sku + ".json")["ports"]
    r1, r2 = load(a, "rules.json"), load(b, "rules.json")
    assert [k for k in policy.V1 if r1[k]["text"] != r2[k]["text"]] == ["R04"]
    print("校验通过。事件、文件、引用、金额、异常拦截及并发隔离均相符。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线复核课程实验的文件、金额与事件。")
    parser.add_argument(
        "--check-source", action="store_true", help="同时核对解压复跑版本的源码指纹"
    )
    options = parser.parse_args()
    verify()
    if options.check_source:
        verify_source()
