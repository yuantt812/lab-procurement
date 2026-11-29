"""Exercise receipt exceptions with a temporary ledger and the public API."""

import csv
import os
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lab import ledger, operations, runtime, server, sources


class ArrivalExceptions(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(runtime, "DATA", folder))
        self.enterContext(patch.object(sources, "DATA", folder))
        self.enterContext(patch.dict(os.environ, {"DB_PROVIDER": "portable", "RULE_PROVIDER": "local"}))
        self.client = self.enterContext(TestClient(server.app))
        self.thread = self.client.post("/api/sessions").json()["thread_id"]
        self.project = f"/api/sessions/{self.thread}/cases/LAB-005"

    @staticmethod
    def receipt(revision=0, **values):
        return {
            "request_id": str(uuid.uuid4()), "expected_revision": revision,
            "kind": "receipt", "doc_id": "TX-E", "received": 2, "rejected": 1,
            "day": 8, "note": "现场记录一台显示器边框裂损",
            **values,
        }

    def register(self, body):
        return self.client.post(self.project + "/changes", json=body)

    def items(self, url=None):
        res = self.client.get((url or self.project) + "/exceptions")
        res.raise_for_status()
        return res.json()

    @staticmethod
    def action(kind, version, actor="陈工", **values):
        return {"request_id": str(uuid.uuid4()), "expected_version": version,
                "action": kind, "actor": actor, **values}

    def mutate(self, item, action):
        return self.client.post(self.project + "/exceptions/" + item + "/actions", json=action)

    def test_source_identity_and_old_receipts(self):
        self.assertEqual(self.items()["items"], [])
        # Emulate an existing session created by the old receipt writer, with no actor.
        first = self.receipt()
        operations.ensure_base(self.thread, "LAB-005")
        event = {k: v for k, v in first.items() if k != "expected_revision"}
        event.update(revision=1, ts=1_700_000_000)
        event["before"], event["after"] = operations.project(ledger.fetch(runtime.DATA, "LAB-005", False), event)
        with closing(runtime.db()) as db, db:
            db.execute("INSERT INTO operations_change VALUES (?,?,?,?,?,?)",
                       (self.thread, "LAB-005", 1, first["request_id"],
                        operations.canonical(first), operations.canonical(event)))
        ticket = self.items()["items"][0]
        self.assertEqual(ticket["id"], "YC-005-0001")
        self.assertEqual(ticket["source_request_id"], first["request_id"])
        self.assertIsNone(ticket["reported_by"])
        self.assertIsNone(ticket["arrival_notice"])
        self.assertIsNone(ticket["project_start"])
        self.assertEqual((ticket["sku"], ticket["doc_id"]), ("E2425H", "TX-E"))
        self.assertEqual((ticket["received"], ticket["rejected"], ticket["accepted"]), (2, 1, 1))
        self.assertEqual((ticket["reason"], ticket["day"]), (first["note"], 8))
        self.assertIsNone(ticket["vendor"])
        # A complete receipt creates no exception. A second real rejection opens a distinct one.
        self.register(self.receipt(1, doc_id="TX-P", rejected=0)).raise_for_status()
        second = self.receipt(2, actor="赵工", calendar_mode="teaching_fixed")
        self.register(second).raise_for_status()
        self.register(second).raise_for_status()
        cases = self.items()
        self.assertEqual([t["id"] for t in cases["items"]], ["YC-005-0003", "YC-005-0001"])
        self.assertEqual(cases["items"][0]["reported_by"], "赵工")
        self.assertEqual(cases["counts"], {"open": 2, "working": 0, "closed": 0})

    def test_guarded_state_transitions_keep_inventory_unchanged(self):
        self.register(self.receipt()).raise_for_status()
        original = self.client.get(self.project).json()
        item = self.items()["items"][0]["id"]
        self.assertEqual(self.mutate(item, self.action("close", 0, note="复核完成")).status_code, 409)
        self.assertEqual(self.mutate(item, self.action("claim", 0, actor="   ")).status_code, 422)
        claim = self.action("claim", 0)
        working = self.mutate(item, claim).json()
        self.assertEqual((working["status"], working["assignee"], working["version"]), ("working", "陈工", 1))
        self.assertEqual(self.mutate(item, claim).json(), working)
        self.assertEqual(self.mutate(item, {**claim, "actor": "另一位"}).status_code, 409)
        self.assertEqual(self.mutate(item, self.action("progress", 0, note="核对中")).status_code, 409)
        self.assertEqual(self.mutate(item, self.action("progress", 1, actor="另一位", note="核对中")).status_code, 409)
        self.assertEqual(self.mutate(item, self.action("progress", 1, note="  ")).status_code, 422)
        self.mutate(item, self.action("progress", 1, note="已核对本次拒收数量")).raise_for_status()
        self.assertEqual(self.mutate(item, self.action("close", 2)).status_code, 422)
        end = self.action("close", 2, note="登记的外观缺陷已核对，后续补件单独验收")
        closed = self.mutate(item, end).json()
        self.assertEqual((closed["status"], closed["outcome"]), ("closed", end["note"]))
        self.assertEqual([h["action"] for h in closed["history"]], ["claim", "progress", "close"])
        self.assertEqual([h["version"] for h in closed["history"]], [1, 2, 3])
        self.assertEqual(self.mutate(item, end).json(), closed)
        self.assertEqual(self.mutate(item, claim).json(), closed)
        self.assertEqual(self.mutate(item, self.action("progress", 3, note="再次操作")).status_code, 409)
        self.assertEqual(self.client.get(self.project).json(), original)
        with TestClient(server.app) as reopened:
            saved = reopened.get(self.project + "/exceptions").json()
        self.assertEqual(saved["items"], [closed])
        self.assertEqual(saved["counts"]["closed"], 1)

    def test_concurrent_claim_and_scoped_identifiers(self):
        self.register(self.receipt()).raise_for_status()
        item = self.items()["items"][0]["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda who: self.mutate(item, self.action("claim", 0, who)), ["陈工", "顾工"]))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        other = self.client.post("/api/sessions").json()["thread_id"]
        for url in (self.project.replace(self.thread, other), self.project.replace("LAB-005", "LAB-001")):
            self.assertEqual(self.items(url)["items"], [])
            response = self.client.post(url + "/exceptions/" + item + "/actions", json=self.action("claim", 0))
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.mutate("YC-005-01", self.action("claim", 0)).status_code, 404)

    def test_fixed_teaching_calendar_with_legacy_horizon(self):
        for project in self.client.get("/api/cases").json():
            self.assertEqual((project["project_start"], project["business_date"], project["business_day"]),
                             ("2026-11-21", "2026-11-29", 8))
            self.assertEqual(project["calendar_mode"], "teaching_fixed")
        calendar = {"actor": "验收人", "calendar_mode": "teaching_fixed"}
        self.assertEqual(self.register(self.receipt(day=9, **calendar)).status_code, 422)
        self.assertEqual(self.register(self.receipt(calendar_mode="teaching_fixed")).status_code, 422)
        self.assertEqual(self.items()["items"], [])
        # Earlier clients could legitimately simulate a later signed delivery.
        self.register(self.receipt(doc_id="TX-P", day=10)).raise_for_status()
        self.register(self.receipt(1, day=10, **calendar)).raise_for_status()
        self.assertEqual(self.register(self.receipt(2, day=11, **calendar)).status_code, 422)

    def test_original_arrival_notices_and_frozen_receipt(self):
        source = ledger.ROOT / "data/arrival-notices.csv"
        with source.open(encoding="utf8", newline="") as file:
            originals = list(csv.DictReader(file))
        self.assertEqual(len(originals), len({r["notice_no"] for r in originals}))
        transit = {case: {} for case in ledger.CASES}
        for case, doc, kind, sku, *_ in ledger.seed_rows():
            if kind == "transit":
                transit[case][doc] = sku
        catalog = self.client.get("/api/cases").json()
        for case in catalog:
            case_id = case["case_id"]
            origin = "LAB-005" if case_id == "LAB-005" else "LAB-001"
            notices = case["arrival_notices"]
            self.assertEqual(notices, {r["doc_id"]: r for r in originals if r["origin_case"] == origin})
            self.assertEqual({doc: r["sku"] for doc, r in notices.items()}, transit[case_id])
            self.assertTrue(all(r["source_unit"] and r["destination"] and r["unit"] for r in notices.values()))
        form = self.receipt(actor="现场甲")
        saved = self.register(form).json()
        expected = next(r for r in originals if r["doc_id"] == "TX-E")
        self.assertEqual(saved["history"][0]["arrival_notice"], expected)
        self.assertEqual(saved["history"][0]["project_start"], "2026-11-21")
        # A later edit to the teaching catalog must not enter a previously signed receipt.
        with tempfile.TemporaryDirectory() as folder:
            changed = Path(folder, "data/arrival-notices.csv")
            changed.parent.mkdir()
            changed.write_text(source.read_text().replace(expected["destination"], "新通知收货点"), encoding="utf8")
            with patch.object(ledger, "ROOT", Path(folder)):
                self.assertEqual(self.register(form).json(), saved)
                self.assertEqual(self.items()["items"][0]["arrival_notice"], expected)


if __name__ == "__main__":
    unittest.main()
