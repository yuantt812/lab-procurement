"""Invoice rows reconcile to the historical decision and do not mix session data."""

import codecs
import csv
import io
import json
import tempfile
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from lab import finance, runtime


class FinanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        change = patch.object(runtime, "DATA", self.data)
        change.start()
        self.addCleanup(change.stop)
        runtime.setup()
        self.thread = str(uuid.uuid4())
        self.other = str(uuid.uuid4())
        for thread in (self.thread, self.other):
            (self.data / "sessions" / thread).mkdir(parents=True)
        app = FastAPI()
        app.include_router(finance.router)
        self.client = TestClient(app)

    def record(self, cents, qty=3, case="LAB-001", revision=0, legacy=False):
        rid = runtime.new_run(self.thread, "财务验收")
        folder = self.data / "sessions" / self.thread / "runs" / rid
        actual = cents * qty
        plan = dict(
            budget=100000,
            served=qty,
            demand=5,
            total=actual,
            balance=100000 - actual,
            decision="工期缺口",
            batches=[dict(room="东区", seats=qty)],
            payments={"甲": [dict(doc="A-04", item="施工", room="东区", qty=qty, unit=cents)]},
            subtotals={"甲": actual},
        )
        if legacy:
            runtime.atomic(folder / "output" / f"{case}-采购核验.md", b"archive")
        else:
            runtime.atomic(
                folder / "input" / "case-revision.json", json.dumps({"case_id": case}).encode()
            )
            plan["case_revision"] = revision
        run = runtime.Run(self.thread, rid, case, "财务验收", folder)
        run.file("write", "work", "allocation.json", json.dumps(plan, ensure_ascii=False).encode())
        run.emit("task_result", state="done", answer="核验完成")
        return rid

    def get(self, route, thread=None):
        return self.client.get(f"/api/sessions/{thread or self.thread}/{route}")

    def test_compare_reconcile_and_export(self):
        previous = self.record(3250, legacy=True)
        current = self.record(4000, qty=4, revision=1)
        self.record(2900, case="LAB-003")
        history = self.get("cases/LAB-001/analyses").json()
        self.assertEqual([r["run_id"] for r in history], [current, previous])
        result = self.get(f"runs/{current}/comparison?against={previous}").json()
        self.assertEqual(result["delta"]["total"], 6250)
        self.assertEqual(
            result["vendors"], [dict(vendor="甲", before=9750, after=16000, delta=6250)]
        )
        self.assertEqual(result["rooms"][0]["delta"], 1)
        file = self.get(f"runs/{current}/finance.csv")
        self.assertTrue(file.content.startswith(codecs.BOM_UTF8))
        self.assertIn("attachment", file.headers["content-disposition"])
        rows = list(csv.DictReader(io.StringIO(file.content.decode("utf-8-sig"))))
        self.assertEqual(sum(Decimal(row["行金额（元）"]) for row in rows), Decimal("160.00"))
        self.assertEqual(rows[0]["原始单据"], "A-04")
        self.assertEqual(rows[0]["核验运行号"], current)

    def test_incompatible_incomplete_and_changed_records(self):
        a = self.record(1900)
        b = self.record(3900, case="LAB-002")
        queued = runtime.new_run(self.thread, "排队中")
        self.assertEqual(self.get(f"runs/{a}/comparison?against={b}").status_code, 422)
        self.assertEqual(self.get(f"runs/{a}/comparison?against={a}").status_code, 422)
        self.assertEqual(self.get(f"runs/{a}/finance.csv", thread=self.other).status_code, 404)
        self.assertEqual(self.get(f"runs/{queued}/finance.csv").status_code, 409)
        self.assertEqual(self.get(f"runs/{a}/finance.csv?plan=funded").status_code, 409)
        file = self.data / "sessions" / self.thread / "runs" / a / "work" / "allocation.json"
        file.write_bytes(file.read_bytes() + b" ")
        self.assertEqual(self.get(f"runs/{a}/finance.csv").status_code, 409)


if __name__ == "__main__":
    unittest.main()
