"""Verify printable historical receipts through their session-scoped HTTP endpoint."""

import os
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lab import ledger, operations, runtime, server, sources


class PrintedReceipts(unittest.TestCase):
    def setUp(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(runtime, "DATA", data))
        self.enterContext(patch.object(sources, "DATA", data))
        self.enterContext(patch.dict(os.environ, {"DB_PROVIDER": "portable", "RULE_PROVIDER": "local"}))
        self.client = self.enterContext(TestClient(server.app))
        self.thread = self.client.post("/api/sessions").json()["thread_id"]
        self.case = f"/api/sessions/{self.thread}/cases/LAB-005"

    def receive(self, revision, *, case=None, **overrides):
        body = {
            "kind": "receipt", "request_id": str(uuid.uuid4()), "expected_revision": revision,
            "doc_id": "TX-E", "received": 2, "rejected": 1, "day": 7,
            "note": "开箱外观复核", "actor": "验收记录员", "calendar_mode": "teaching_fixed",
            **overrides,
        }
        response = self.client.post((case or self.case) + "/changes", json=body)
        response.raise_for_status()
        return response.json()["revision"]

    def get(self, revision, case=None):
        return self.client.get(f"{case or self.case}/receipts/{revision}/print")

    def parse(self, response):
        response.raise_for_status()
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("no-store", response.headers["cache-control"])
        dom = BeautifulSoup(response.content, "html.parser", from_encoding="utf8")
        fields = {d.get_text(strip=True): d.find_next_sibling("dd").get_text(strip=True)
                  for d in dom.select("dl dt")}
        quantities = [int(td.get_text(strip=True)) for td in dom.select("tbody td")[1:]]
        return dom, fields, quantities

    def test_two_partial_receipts_keep_per_lot_remaining_and_first_print(self):
        first_revision = self.receive(0)
        first = self.get(first_revision)
        dom, fields, counts = self.parse(first)
        self.assertEqual(counts, [2, 1, 1, 2])
        self.assertEqual(fields["签收日"], "2026-11-28（D+7）")
        self.assertEqual(fields["到货通知"], "DH-1121-052")
        self.assertEqual(dom.title.get_text(strip=True), "SH-005-0001 · 到货验收回单")

        # Another batch is received between the two deliveries of this lot.
        self.receive(1, doc_id="TX-P", received=1, rejected=0, actor=None)
        self.assertEqual(self.parse(self.get(2))[1]["收货经办人"], "未填写")
        second_revision = self.receive(2, day=8, rejected=0, actor="复核记录员")
        latest, fields, counts = self.parse(self.get(second_revision))
        self.assertEqual(counts, [2, 2, 0, 0])
        self.assertEqual(fields["收货经办人"], "复核记录员")
        self.assertEqual(fields["签收日"], "2026-11-29（D+8）")
        self.assertEqual(fields["原到货单"], "TX-E")
        self.assertEqual(latest.title.get_text(strip=True), "SH-005-0003 · 到货验收回单")
        self.assertEqual(self.get(1).content, first.content)

    def test_historical_print_uses_frozen_notice_after_catalog_changes(self):
        self.receive(0)
        original = self.get(1).content
        with tempfile.TemporaryDirectory() as temp:
            changed = Path(temp, "data/arrival-notices.csv")
            changed.parent.mkdir()
            source = ledger.ROOT / "data/arrival-notices.csv"
            changed.write_text(source.read_text(encoding="utf8").replace("DH-1121-052", "变更后的通知"),
                               encoding="utf8")
            with patch.object(ledger, "ROOT", Path(temp)):
                self.receive(1, day=8)
                _, fresh, _ = self.parse(self.get(2))
                self.assertEqual(fresh["到货通知"], "变更后的通知")
                self.assertEqual(self.get(1).content, original)
        with TestClient(server.app) as reopened:
            self.assertEqual(reopened.get(self.case + "/receipts/1/print").content, original)

    def test_actor_and_receipt_note_remain_text_on_the_printed_page(self):
        actor = "收货 <em>甲</em>"
        note = "两方复核 & 签名 <strong>检查</strong>，记录中有双引号 \"和单引号 '。"
        self.receive(0, actor=actor, note=note)
        response = self.get(1)
        dom, fields, _ = self.parse(response)
        self.assertEqual(fields["收货经办人"], actor)
        self.assertEqual(dom.select_one("p.description").get_text(), note)
        self.assertIsNone(dom.select_one("dl dd em"))
        self.assertIsNone(dom.select_one("p.description strong"))
        self.assertIn("&lt;strong&gt;", response.text)

    def test_legacy_receipt_renders_only_information_on_its_original_record(self):
        operations.ensure_base(self.thread, "LAB-005")
        key = str(uuid.uuid4())
        legacy = dict(kind="receipt", doc_id="TX-E", received=3, rejected=1, day=7,
                      note="历史签收单", request_id=key)
        event = dict(legacy, revision=1, ts=1_700_000_000)
        event["before"], event["after"] = operations.project(ledger.fetch(runtime.DATA, "LAB-005", False), event)
        with closing(runtime.db()) as db, db:
            db.execute("INSERT INTO operations_change VALUES (?,?,?,?,?,?)",
                       (self.thread, "LAB-005", 1, key, operations.canonical(dict(legacy, expected_revision=0)),
                        operations.canonical(event)))
        dom, fields, counts = self.parse(self.get(1))
        self.assertEqual(fields["签收日"], "D+7")
        for field in ["发货单位", "收货地点", "到货通知", "收货经办人"]:
            self.assertEqual(fields[field], "原单未登记")
        self.assertEqual(counts, [3, 2, 1, 1])
        self.assertIn("E2425H", dom.select_one("tbody td").get_text())
        self.assertEqual(dom.select_one("p.description").get_text(), "历史签收单")

    def test_other_sessions_projects_and_nonreceipt_revisions_are_scoped(self):
        self.receive(0, note="第一会话的现场备注")
        other_thread = self.client.post("/api/sessions").json()["thread_id"]
        other_case = f"/api/sessions/{other_thread}/cases/LAB-005"
        self.assertEqual(self.get(1, other_case).status_code, 404)
        self.assertEqual(self.get(1, self.case.replace("LAB-005", "LAB-001")).status_code, 404)
        self.assertEqual(self.get(2).status_code, 404)
        self.receive(0, case=other_case, note="另一会话的现场备注")
        self.assertNotIn("第一会话", self.get(1, other_case).text)
        self.assertNotIn("另一会话", self.get(1).text)
        budget = dict(kind="budget", doc_id="REQ-EXAM", expected_revision=1,
                      request_id=str(uuid.uuid4()), value=1400000, note="预算复核")
        self.client.post(self.case + "/changes", json=budget).raise_for_status()
        self.assertEqual(self.get(2).status_code, 404)


if __name__ == "__main__":
    unittest.main()
