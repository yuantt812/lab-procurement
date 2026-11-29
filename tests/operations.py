"""Exercise the public case lifecycle with real sessions, agent routing and solver."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lab import agents, runtime, server, sources


class Operations(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.data = Path(folder)
        self.enterContext(patch.dict(os.environ, {
            "DB_PROVIDER": "portable", "WEB_PROVIDER": "snapshot",
            "RULE_PROVIDER": "local", "ROUTER_PROVIDER": "rules",
        }))
        self.enterContext(patch.object(runtime, "DATA", self.data))
        self.enterContext(patch.object(sources, "DATA", self.data))
        self.client = self.enterContext(TestClient(server.app))
        self.thread = self.client.post("/api/sessions").json()["thread_id"]
        self.case = f"/api/sessions/{self.thread}/cases/LAB-001"

    def body(self, kind, doc, revision, **values):
        return dict(kind=kind, doc_id=doc, expected_revision=revision,
                    request_id=str(uuid.uuid4()), note="现场登记", **values)

    def change(self, kind, doc, revision, **values):
        return self.client.post(self.case + "/changes", json=self.body(kind, doc, revision, **values))

    def submit(self, question="生成本单采购分单并核验预算"):
        response = self.client.post(f"/api/sessions/{self.thread}/runs",
                                    json={"case_id": "LAB-001", "question": question})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def wait(self, run):
        with self.client.websocket_connect(f"/ws/{self.thread}/{run['run_id']}") as ws:
            while True:
                event = ws.receive_json()
                if event["event"] == "task_result":
                    self.assertEqual(event["state"], "done", event)
                    return event["answer"]

    def test_revision_conflicts_and_retries(self):
        self.assertEqual(self.client.get(self.case).json()["revision"], 0)
        body = self.body("quote_day", "B-P", 0, value=6)
        for note in ("", "   "):
            self.assertEqual(self.client.post(self.case + "/changes", json={**body, "note": note}).status_code, 422)
        applied = self.client.post(self.case + "/changes", json=body)
        self.assertEqual(applied.status_code, 200)
        duplicate = self.client.post(self.case + "/changes", json=body)
        self.assertEqual(duplicate.json(), applied.json())
        reused = self.client.post(self.case + "/changes", json={**body, "value": 7})
        self.assertEqual(reused.status_code, 409)
        self.assertEqual(self.change("budget", "REQ-01", 0, value=2000000).status_code, 409)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(self.change, "demand", "ROOM-A", 1, value=x) for x in (10, 11)]
            self.assertEqual(sorted(f.result().status_code for f in futures), [200, 409])
        final = self.client.get(self.case).json()
        self.assertEqual([r["revision"] for r in final["history"]], [1, 2])
        rows = {r["doc_id"]: r for r in final["rows"]}
        self.assertEqual(rows["REQ-01"]["qty"], rows["ROOM-A"]["qty"] + rows["ROOM-B"]["qty"])
        other = self.client.post("/api/sessions").json()["thread_id"]
        self.assertEqual(self.client.get(self.case.replace(self.thread, other)).json()["revision"], 0)
        self.assertEqual(self.client.get(self.case.replace("001", "999")).status_code, 404)

    def test_receipt_conserves_units_and_quarantines_overdue_balance(self):
        for bad in ({"received": 3, "rejected": 0, "day": 8}, {"received": 2, "rejected": 3, "day": 8}):
            self.assertEqual(self.change("receipt", "PO-E", 0, **bad).status_code, 422)
        self.assertEqual(self.change("receipt", "A-E", 0, received=1, rejected=0, day=8).status_code, 422)
        self.assertEqual(self.change("quote_day", "A-E", 0, value=True).status_code, 422)
        change = self.change("receipt", "PO-E", 0, received=1, rejected=0, day=9)
        self.assertEqual(change.status_code, 200)
        rows = {r["doc_id"]:r for r in change.json()["rows"]}
        self.assertEqual((rows["RC-0001"]["qty"], rows["RC-0001"]["day_no"]), (1, 9))
        self.assertEqual((rows["PO-E"]["qty"], rows["PO-E"]["locked_qty"]), (1, 1))
        answer = self.wait(self.submit("仅查库存台账与可调拨、在途数量"))
        self.assertIn("可调拨 3 台，在途 1 台", answer)
        self.assertIn("余量交期待确认", answer)
        self.assertEqual(self.change("receipt", "PO-E", 1, received=1, rejected=1, day=8).status_code, 422)
        final = self.change("receipt", "PO-E", 1, received=1, rejected=1, day=10).json()
        rows = {r["doc_id"]:r for r in final["rows"]}
        self.assertEqual(rows["PO-E"]["qty"], 0)
        self.assertNotIn("RC-0002", rows)
        self.assertEqual(self.change("receipt", "PO-E", 2, received=1, rejected=0, day=10).status_code, 422)
        self.assertEqual(self.client.get(self.case).json()["revision"], 2)

    def test_submission_freezes_business_revision_before_agent_execution(self):
        initial = self.client.get(self.case).json()
        entered, release = threading.Event(), threading.Event()

        def delayed(run):
            entered.set()
            if not release.wait(12):
                raise RuntimeError("未收到测试释放信号")
            return agents.execute(run)

        with patch.object(server, "execute", delayed):
            run0 = self.submit()
            self.assertTrue(entered.wait(4))
            try:
                changed = self.change("quote_day", "B-P", 0, value=6).json()
            finally:
                release.set()
            self.assertIn("22/22", self.wait(run0))
        run1 = self.submit()
        self.assertIn("19/22", self.wait(run1))
        for run, state in [(run0, initial), (run1, changed)]:
            base = self.data / "sessions" / self.thread / "runs" / run["run_id"]
            frozen = json.loads((base / "input/case-revision.json").read_text())
            result = json.loads((base / "work/allocation.json").read_text())
            self.assertEqual(frozen["revision"], state["revision"])
            self.assertEqual(result["case_revision"], run["case_revision"])
            self.assertEqual(result["case_sha256"], state["sha256"])
            self.assertIn(state["sha256"], (base / "output/LAB-001-采购核验.md").read_text())

    def test_registered_source_drift_prevents_a_decision(self):
        import sqlite3
        self.client.get(self.case).raise_for_status()
        with sqlite3.connect(self.data / "ledger.sqlite") as db:
            db.execute("UPDATE ledger SET qty=0 WHERE case_id='LAB-001' AND doc_id='ST-P'")
        self.assertIn("待核验", self.wait(self.submit()))
        self.assertFalse(list(self.data.glob("sessions/*/runs/*/work/allocation.json")))

    def test_budget_funded_alternative_is_computed(self):
        self.change("budget", "REQ-01", 0, value=1200000).raise_for_status()
        run = self.submit()
        self.assertIn("超支 82.00", self.wait(run))
        base = self.data / "sessions" / self.thread / "runs" / run["run_id"]
        result = json.loads((base / "work/allocation.json").read_text())
        self.assertEqual(result["total"], 1208200)
        self.assertEqual((result["funded_plan"]["served"], result["funded_plan"]["total"]), (21, 1119900))
        self.assertIn("11,199.00", (base / "output/LAB-001-采购核验.md").read_text())

    def test_rejected_lot_changes_payable_plan(self):
        self.change("receipt", "PO-E", 0, received=2, rejected=2, day=8).raise_for_status()
        run = self.submit()
        self.wait(run)
        base = self.data / "sessions" / self.thread / "runs" / run["run_id"]
        plan = json.loads((base / "work/allocation.json").read_text())
        self.assertEqual(plan["served"], 22)
        self.assertGreater(plan["total"], 1208200)
        self.assertFalse(any(p["doc"] == "PO-E" for batch in plan["batches"] for p in batch["picked"]))
        self.assertIn("拒收 2", (base / "output/LAB-001-采购核验.md").read_text())

    def test_three_room_acceptance_and_hard_budget(self):
        url = self.case.replace("LAB-001", "LAB-005")
        event = self.body("receipt", "TX-E", 0, received=4, rejected=2, day=8)
        self.client.post(url + "/changes", json=event).raise_for_status()
        response = self.client.post(f"/api/sessions/{self.thread}/runs", json={
            "case_id": "LAB-005", "question": "核验采购预算并生成分单",
        })
        self.assertEqual(response.status_code, 202)
        run = response.json()
        answer = self.wait(run)
        self.assertIn("超支 865.00", answer)
        self.assertIn("不能作为签收日后的补单指令", answer)
        base = self.data / "sessions" / self.thread / "runs" / run["run_id"]
        plan = json.loads((base / "work/allocation.json").read_text())
        self.assertEqual((plan["served"], plan["total"]), (32, 1506500))
        self.assertEqual((plan["funded_plan"]["served"], plan["funded_plan"]["total"]), (31, 1410200))
        report = (base / "output/LAB-005-采购核验.md").read_text()
        for piece in ("跨型号供货配额", "98.00", "TX-E", "拒收 2", "不能作为签收日后的补单指令"):
            self.assertIn(piece, report)

    def test_carrier_quota_reprices_cross_model_allocation(self):
        url = self.case.replace("LAB-001", "LAB-005") + "/changes"
        body = self.body("quota", "QH-CAP", 0, value=15)
        for invalid in ({"value": -1}, {"value": 10001}, {"doc_id": "QH-P"}):
            self.assertEqual(self.client.post(url, json={**body, **invalid}).status_code, 422)
        response = self.client.post(url, json=body)
        self.assertEqual(response.json()["history"][0]["before"], "11 台")
        run = self.client.post(f"/api/sessions/{self.thread}/runs", json={
            "case_id": "LAB-005", "question": "核验采购预算并生成分单",
        }).json()
        self.wait(run)
        base = self.data / "sessions" / self.thread / "runs" / run["run_id"]
        plan = json.loads((base / "work/allocation.json").read_text())
        self.assertEqual(plan["quotas"], [{"doc": "QH-CAP", "vendor": "启衡", "used": 13, "limit": 15}])
        self.assertEqual(plan["served"], 32)
        self.assertEqual(plan["total"], 1397500 - 23400)
        self.assertIn("13/15", (base / "output/LAB-005-采购核验.md").read_text())

    def test_case_specific_uploads_are_isolated_within_a_session(self):
        url = f"/api/sessions/{self.thread}/uploads"
        for suffix, name, content in [
            ("", "公共.txt", "会话共用"),
            ("?case_id=LAB-001", "签收.txt", "一号申请"),
            ("?case_id=LAB-002", "签收.txt", "二号申请"),
            ("?case_id=LAB-002", "二号专属.txt", "只属于二号"),
        ]:
            self.client.post(url + suffix, files={"file": (name, content.encode(), "text/plain")}).raise_for_status()
        run = self.submit()
        self.wait(run)
        base = self.data / "sessions" / self.thread / "runs" / run["run_id"]
        report = (base / "output/LAB-001-采购核验.md").read_text()
        self.assertIn("会话共用", report)
        self.assertIn("一号申请", report)
        self.assertNotIn("二号", report)
        self.assertFalse((base / "input/二号专属.txt").exists())


if __name__ == "__main__":
    unittest.main()
