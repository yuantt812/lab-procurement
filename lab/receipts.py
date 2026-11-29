"""Print a receipt using the original lot and immutable entries through that receipt."""

import json
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from string import Template
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from . import runtime

router = APIRouter(prefix="/api/sessions/{thread}/cases/{case}")
TEMPLATE = Template(
    (Path(__file__).parent / "templates" / "receipt.html").read_text(encoding="utf-8")
)


def receipt_values(thread: str, case: str, revision: int):
    with closing(runtime.db()) as db:
        db.execute("BEGIN")
        entry = db.execute(
            "SELECT event_json FROM operations_change WHERE thread=? AND case_id=? AND revision=?",
            (thread, case, revision),
        ).fetchone()
        if not entry:
            raise HTTPException(404, "找不到这张收货回单")
        receipt = json.loads(entry[0])
        if receipt["kind"] != "receipt":
            raise HTTPException(404, "这次变更没有收货回单")
        baseline = db.execute(
            "SELECT rows_json FROM operations_base WHERE thread=? AND case_id=?", (thread, case)
        ).fetchone()
        lots = json.loads(baseline[0])
        lot = next(row for row in lots if row["doc_id"] == receipt["doc_id"])
        request = next(row for row in lots if row["kind"] == "request")
        previous_total = db.execute(
            """SELECT SUM(json_extract(CAST(event_json AS TEXT),'$.received'))
               FROM operations_change WHERE thread=? AND case_id=? AND revision<=?
               AND json_extract(CAST(event_json AS TEXT),'$.kind')='receipt'
               AND json_extract(CAST(event_json AS TEXT),'$.doc_id')=?""",
            (thread, case, revision, lot["doc_id"]),
        ).fetchone()[0]

    details = receipt.get("arrival_notice") or {}
    start = receipt.get("project_start")
    actual = f"D+{receipt['day']}"
    if start:
        day = date.fromisoformat(start) + timedelta(days=receipt["day"])
        actual = f"{day.isoformat()}（{actual}）"
    registered = datetime.fromtimestamp(receipt["ts"], tz=ZoneInfo("Asia/Shanghai"))
    return {
        "number": f"SH-{case.removeprefix('LAB-')}-{revision:04d}",
        "case": case,
        "request": request["doc_id"],
        "doc": lot["doc_id"],
        "revision": revision,
        "actor": receipt.get("actor") or ("未填写" if start else "原单未登记"),
        "unit": details.get("unit") or "件",
        "item": details.get("item_name") or "物料",
        "sku": lot["sku"],
        "source": details.get("source_unit") or "原单未登记",
        "destination": details.get("destination") or "原单未登记",
        "notice": details.get("notice_no") or "原单未登记",
        "business_date": actual,
        "received": receipt["received"],
        "accepted": receipt["received"] - receipt["rejected"],
        "rejected": receipt["rejected"],
        "remaining": lot["qty"] - previous_total,
        "note": receipt["note"],
        "registered": registered.strftime("%Y-%m-%d %H:%M"),
    }


@router.get("/receipts/{revision}/print", response_class=HTMLResponse)
def print_receipt(thread: uuid.UUID, case: str, revision: int):
    values = receipt_values(str(thread), case, revision)
    return HTMLResponse(
        TEMPLATE.substitute({key: escape(str(value)) for key, value in values.items()}),
        headers={"Cache-Control": "private, no-store"},
    )
