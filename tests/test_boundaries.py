"""Regression checks for the four gaps found in the course submission review.

All requests use the real FastAPI routes and a private teaching database. Only
the proposal from the remote classifier is stubbed in the model comparison.
"""

import json
import multiprocessing
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from lab import agents, ledger, operations, runtime, server, sources

MIXED = "核验 LAB-001 并生成采购分单"
STOCK = "仅查 LAB-001 的库存和在途数量，不需要预算。"
WEB = "仅查厂家公开资料中两款显示器的接口，不用查库存。"
REPORT = "LAB-001-采购核验.md"


def stop_after_output(data, session_url):
    """Runs in a disposable process against the test's portable database."""
    runtime.DATA = sources.DATA = data
    original = runtime.Run.file

    def write_then_exit(run, op, area, name, content=None):
        value = original(run, op, area, name, content)
        if op == "write" and area == "output" and name == REPORT:
            os._exit(45)  # Stop after the file event, before task_result.
        return value

    with patch.object(runtime.Run, "file", write_then_exit), TestClient(server.app) as client:
        client.post(session_url + "/runs", json={"question": MIXED}).raise_for_status()
        # The server lifespan waits for its jobs when leaving TestClient.


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "DB_PROVIDER": "portable", "ROUTER_PROVIDER": "rules",
            "WEB_PROVIDER": "snapshot", "RULE_PROVIDER": "local",
        }))
        self.enterContext(patch.object(runtime, "DATA", self.data))
        self.enterContext(patch.object(sources, "DATA", self.data))
        self.client = self.enterContext(TestClient(server.app))
        self.thread = self.client.post("/api/sessions").json()["thread_id"]
        self.base = f"/api/sessions/{self.thread}"

    def ask(self, question=MIXED):
        response = self.client.post(self.base + "/runs", json={"question": question})
        self.assertEqual(response.status_code, 202, response.text)
        rid = response.json()["run_id"]
        self.url = f"{self.base}/runs/{rid}"
        self.folder = self.data / "sessions" / self.thread / "runs" / rid
        self.events = []
        with self.client.websocket_connect(f"/ws/{self.thread}/{rid}") as ws:
            while True:
                event = ws.receive_json()
                self.events.append(event)
                if event["event"] == "task_result":
                    break
        self.assertEqual(event["state"], "done", event)
        return event["answer"]

    def roles(self):
        return [e["name"] for e in self.events if e["event"] == "assistant_call"]

    def assert_no_purchase(self):
        self.assertEqual(self.client.get(self.url + "/files").json(), [])
        self.assertEqual(self.client.get(self.url + "/finance.csv").status_code, 409)
        self.assertFalse((self.folder / "work/allocation.json").exists())

    def test_negated_terms_do_not_expand_the_requested_scope(self):
        for question, expected in [
            (STOCK, "ledger"),
            ("只查 LAB-001 的库存，不用生成采购单。", "ledger"),
            ("无需分单，只查询采购台账的锁定量。", "ledger"),
            ("不要预算只查库存", "ledger"),
            ("仅查库存和在途数量不需要核验费用", "ledger"),
            ("只查库存，预算不用算。", "ledger"),
            ("只查库存，预算和采购单都不需要。", "ledger"),
            ("仅核验库存和在途，采购预算不需要计算。", "ledger"),
            ("不要预算，只要库存与在途。", "ledger"),
            (WEB, "web"),
            ("不查库存，仅查询厂家规格和视频输入。", "web"),
            ("只想知道两款显示器的型号参数，不需要台账。", "web"),
        ]:
            with self.subTest(question=question):
                self.ask(question)
                self.assertEqual(self.roles(), [expected])
                self.assert_no_purchase()

    def test_model_proposal_is_recorded_and_explicit_scope_wins(self):
        with patch.dict(os.environ, {"ROUTER_PROVIDER": "deepseek"}):
            for proposed in ("stock", "mixed", "web"):
                with self.subTest(proposed=proposed), patch.object(
                    agents, "choose", side_effect=lambda *a: proposed if a[3] == "category" else "P2425H"
                ):
                    self.ask(STOCK)
                    route = next(e for e in self.events if e["event"] == "route")
                    self.assertEqual((route["proposed"], route["intent"]), (proposed, "stock"))
                    self.assertEqual(route["corrected"], proposed != "stock")
                    self.assertEqual(self.roles(), ["ledger"])
                    self.assert_no_purchase()

    def test_conflicting_or_negative_only_scope_needs_clarification(self):
        for question in ("仅查库存，同时生成采购分单", "不用查库存，也不需要预算", "不要查库存，给我生成采购分单"):
            with self.subTest(question=question):
                answer = self.ask(question)
                self.assertEqual(self.roles(), [])
                self.assertIn("请", answer)
                self.assert_no_purchase()

    def test_new_session_web_query_never_opens_ledger(self):
        with patch.object(ledger, "fetch", side_effect=AssertionError("不应查台账")) as fetch:
            answer = self.ask(WEB)
            fetch.assert_not_called()
        self.assertIn("P2425H", answer)
        self.assertIn("E2425H", answer)
        self.assertEqual(self.roles(), ["web"])
        self.assert_no_purchase()

    def test_request_for_one_model_stays_on_that_model(self):
        answer = self.ask("只查 Dell P2425H 的厂家接口。")
        self.assertIn("P2425H", answer)
        self.assertNotIn("E2425H", answer)
        self.assertFalse((self.folder / "work/E2425H.json").exists())
        self.assert_no_purchase()

    def test_explicit_mixed_request_still_produces_a_purchase(self):
        self.assertIn("12,082.00", self.ask("核对库存并生成采购分单，不用再解释过程。"))
        self.assertEqual(self.roles(), ["ledger", "rules", "web"])
        self.assertEqual(self.client.get(self.url + "/finance.csv").status_code, 200)

    def upload(self, name, text, case=True):
        url = self.base + "/uploads" + ("?case_id=LAB-001" if case else "")
        response = self.client.post(url, files={"file": (name, text.encode(), "text/plain")})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["sha256"], runtime.digest(text.encode()))

    def test_upload_suffixes_are_copied_and_read_exactly_once(self):
        markers = ["北楼施工", "南楼施工", "西楼施工"]
        for index, suffix in enumerate(("txt", "TXT", "Txt")):
            self.upload(f"机房{index}." + suffix, markers[index])
        self.ask()
        md = self.client.get(self.url + "/files/" + REPORT).raise_for_status()
        for mark in markers:
            self.assertEqual(md.text.count(mark), 1)
        for action in ("file_write", "file_read"):
            notes = [e for e in self.events if e["event"] == action and
                     e.get("area") == "input" and e["name"].lower().endswith(".txt")]
            self.assertEqual(len(notes), 3)
        meta, = self.client.get(self.url + "/files").json()
        self.assertEqual(meta["sha256"], runtime.digest(md.content))

    def test_case_note_overrides_global_and_snapshot_never_changes(self):
        self.upload("说明.txt", "通用备注", case=False)
        self.upload("说明.TXT", "第一次现场记录")
        self.ask()
        url = self.url + "/files/" + REPORT
        first = self.client.get(url).raise_for_status().content
        self.assertIn("第一次现场记录", first.decode())
        self.assertNotIn("通用备注", first.decode())
        self.upload("说明.Txt", "补充后的记录")
        self.ask()
        updated = self.client.get(self.url + "/files/" + REPORT).raise_for_status().text
        self.assertIn("补充后的记录", updated)
        self.assertNotIn("第一次现场记录", updated)
        self.assertNotIn("通用备注", updated)
        self.assertEqual(first, self.client.get(url).content)

    def test_older_uppercase_uploads_remain_readable(self):
        folder = self.data / "sessions" / self.thread / "uploads"
        (folder / "遗留.TXT").write_text("历史备注", encoding="utf-8")
        self.ask()
        self.assertIn("历史备注", self.client.get(self.url + "/files/" + REPORT).text)

    def test_direct_submission_pins_the_ledger_before_dispatch(self):
        self.assertIn("22/22", self.ask())
        snapshot = json.loads((self.folder / "input/case-revision.json").read_bytes())
        self.assertEqual(snapshot["revision"], 0)
        rows = ledger.fetch(self.data, "LAB-001", False)
        self.assertEqual(snapshot["base_sha256"], runtime.digest(operations.canonical(rows)))

    def test_direct_submission_stops_if_quote_changes_while_queued(self):
        def change_after_freeze(run):
            with sqlite3.connect(self.data / "ledger.sqlite") as db:
                db.execute("UPDATE ledger SET day_no=6 WHERE case_id='LAB-001' AND doc_id='B-P'")
            return agents.execute(run)

        with patch.object(server, "execute", change_after_freeze):
            answer = self.ask()
        self.assertIn("待核验", answer)
        self.assertIn("基线不符", answer)
        self.assertEqual(self.roles(), ["ledger"])
        self.assertNotIn("9,433", answer)
        self.assertFalse((self.folder / "work/allocation.json").exists())
        self.assertEqual(self.client.get(self.url + "/finance.csv").status_code, 409)

    def test_direct_inventory_never_reads_quotes_or_poisons_the_next_purchase(self):
        with patch.object(ledger, "fetch", wraps=ledger.fetch) as fetch:
            self.ask(STOCK)
        self.assertEqual([call.args[2] for call in fetch.call_args_list], [True, True])
        data = json.loads((self.folder / "input/case-revision.json").read_bytes())
        self.assertIn("base_stock_sha256", data)
        self.assertNotIn("base_sha256", data)
        self.assert_no_purchase()
        self.assertIn("12,082.00", self.ask())
        self.assertEqual(self.client.get(self.url + "/finance.csv").status_code, 200)

    def test_model_cannot_expand_a_stock_snapshot_into_unpinned_procurement(self):
        with patch.dict(os.environ, {"ROUTER_PROVIDER": "deepseek"}), patch.object(
            agents, "choose", return_value="mixed"
        ):
            answer = self.ask("库存还有多少？")
        self.assertIn("未登记台账基线", answer)
        self.assertEqual(self.roles(), ["ledger"])
        self.assertFalse((self.folder / "work/allocation.json").exists())
        self.assertEqual(self.client.get(self.url + "/finance.csv").status_code, 409)

    def test_direct_stock_submission_detects_drift(self):
        def lose_stock(run):
            with sqlite3.connect(self.data / "ledger.sqlite") as db:
                db.execute("UPDATE ledger SET qty=1 WHERE case_id='LAB-001' AND doc_id='ST-P'")
            return agents.execute(run)

        with patch.object(server, "execute", lose_stock):
            self.assertIn("待核验。原始台账", self.ask("只查库存"))
        self.assert_no_purchase()

    def test_unavailable_baseline_does_not_create_a_queued_task(self):
        with patch.object(ledger, "fetch", side_effect=sqlite3.OperationalError):
            response = self.client.post(self.base + "/runs", json={"question": MIXED})
        self.assertEqual(response.status_code, 503)
        with sqlite3.connect(self.data / "progress.sqlite") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)

    def staged(self):
        rid = runtime.new_run(self.thread, MIXED)
        self.url = f"{self.base}/runs/{rid}"
        self.folder = self.data / "sessions" / self.thread / "runs" / rid
        run = runtime.Run(self.thread, rid, "LAB-001", MIXED, self.folder)
        run.emit("session_created", case=run.case)
        run.file("write", "output", REPORT, "可按期交付".encode())
        return run

    def assert_blocked(self):
        self.assertEqual(self.client.get(self.url + "/files").json(), [])
        self.assertEqual(self.client.get(self.url + "/files/" + REPORT).status_code, 409)
        self.assertEqual(self.client.get(self.url + "/finance.csv").status_code, 409)

    def test_written_report_is_private_until_success(self):
        run = self.staged()
        self.assert_blocked()
        run.emit("task_result", state="failed", answer="执行失败")
        self.assert_blocked()

    def test_restart_after_report_write_blocks_both_exports(self):
        worker = multiprocessing.get_context("spawn").Process(
            target=stop_after_output, args=(self.data, self.base)
        )
        worker.start()
        worker.join(timeout=45)
        if worker.is_alive():
            worker.terminate()
            worker.join()
            self.fail("没有在核验单写入后中断")
        self.assertEqual(worker.exitcode, 45)
        with sqlite3.connect(self.data / "progress.sqlite") as db:
            rid, state = db.execute("SELECT id, state FROM runs WHERE thread=?", (self.thread,)).fetchone()
        self.assertEqual(state, "running")
        self.url = f"{self.base}/runs/{rid}"
        output = self.data / "sessions" / self.thread / "runs" / rid / "output" / REPORT
        self.assertIn("可按期交付", output.read_text(encoding="utf-8"))
        self.assertEqual(runtime.events_after(rid, 0)[-1]["name"], REPORT)
        runtime.setup()  # Same recovery path as the ASGI lifespan on restart.
        self.assertEqual(self.client.get(self.url).json()["state"], "interrupted")
        self.assert_blocked()
        self.assertIn("22/22", self.ask())
        self.assertEqual(self.client.get(self.url + "/files/" + REPORT).status_code, 200)

    def test_download_checks_the_recorded_output_digest(self):
        self.ask()
        self.assertEqual(self.client.get(self.url + "/files/" + REPORT).status_code, 200)
        (self.folder / "output" / REPORT).write_bytes(b"unexpected content")
        self.assertEqual(self.client.get(self.url + "/files").json(), [])
        self.assertEqual(self.client.get(self.url + "/files/" + REPORT).status_code, 409)

    def test_unrecorded_output_and_wrong_session_are_not_published(self):
        self.ask()
        (self.folder / "output/额外.md").write_bytes(b"unexpected")
        listing = self.client.get(self.url + "/files").json()
        self.assertEqual([r["name"] for r in listing], [REPORT])
        self.assertEqual(self.client.get(self.url + "/files/额外.md").status_code, 404)
        other = self.client.post("/api/sessions").json()["thread_id"]
        for suffix in ("/files", "/files/" + REPORT):
            self.assertEqual(
                self.client.get(self.url.replace(self.thread, other) + suffix).status_code, 404
            )

    def test_done_with_missing_evidence_can_download_only_the_review_note(self):
        answer = self.ask("核验 LAB-004 并生成采购分单")
        self.assertIn("待核验", answer)
        meta, = self.client.get(self.url + "/files").json()
        md = self.client.get(self.url + "/files/" + meta["name"]).raise_for_status()
        self.assertIn("待核验", md.text)
        self.assertEqual(self.client.get(self.url + "/finance.csv").status_code, 409)
