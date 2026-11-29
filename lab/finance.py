"""Financial exports and comparisons from completed, session-owned verification runs."""

import csv
import io
import json
import uuid
from contextlib import closing
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from . import ledger, runtime

router = APIRouter(prefix="/api/sessions/{thread}")
METRICS = ("total", "budget", "balance", "served", "demand")


def run_case(folder: Path):
    frozen = folder / "input" / "case-revision.json"
    if frozen.is_file():
        return json.loads(frozen.read_bytes())["case_id"]
    # Pre-revision runs still have a uniquely named published report.
    for case in ledger.CASES:
        if (folder / "output" / f"{case}-采购核验.md").is_file():
            return case
    return None


def read_plan(folder):
    path = folder / "work" / "allocation.json"
    if not path.is_file():
        return None
    raw = path.read_bytes()
    with closing(runtime.db()) as db:
        write = db.execute(
            "SELECT json_extract(payload,'$.sha256') FROM events WHERE run=? "
            "AND json_extract(payload,'$.event')='file_write' "
            "AND json_extract(payload,'$.area')='work' AND json_extract(payload,'$.name')='allocation.json' "
            "ORDER BY seq DESC LIMIT 1",
            (folder.name,),
        ).fetchone()
    if not write or write[0] != runtime.digest(raw):
        raise HTTPException(409, "分单与运行时写入摘要不一致，请重新核验")
    return json.loads(raw)


def brief(rid, case, plan):
    item = {
        "run_id": str(rid),
        "case_id": case,
        "revision": plan.get("case_revision", 0),
        "decision": plan["decision"],
        **{k: plan[k] for k in METRICS},
    }
    alternative = plan.get("funded_plan")
    if alternative is not None:
        item["funded_plan"] = {k: alternative[k] for k in METRICS}
    return item


def complete(thread, rid):
    row = runtime.get_run(str(rid))
    if not row or row["thread"] != str(thread):
        raise HTTPException(404, "找不到本会话的核验记录")
    if row["state"] != "done":
        raise HTTPException(409, "本次核验尚未完成")
    folder = runtime.DATA / "sessions" / str(thread) / "runs" / str(rid)
    plan = read_plan(folder)
    case = run_case(folder)
    if not plan or not case:
        raise HTTPException(409, "本次核验未生成完整财务分单")
    return brief(rid, case, plan), plan


@router.get("/cases/{case}/analyses")
def analyses(thread: uuid.UUID, case: str):
    root = runtime.DATA / "sessions" / str(thread)
    if not root.is_dir() or case not in ledger.CASES:
        raise HTTPException(404, "找不到对应的会话或案例")
    with closing(runtime.db()) as db:
        runs = db.execute(
            "SELECT id FROM runs WHERE thread=? AND state='done' ORDER BY ts DESC, id",
            (str(thread),),
        ).fetchall()
    results = []
    for row in runs:
        folder = root / "runs" / row["id"]
        if run_case(folder) == case:
            plan = read_plan(folder)
            if plan:
                results.append(brief(row["id"], case, plan))
    return results


def differences(key, left, right):
    return [
        {
            key: name,
            "before": left.get(name, 0),
            "after": right.get(name, 0),
            "delta": right.get(name, 0) - left.get(name, 0),
        }
        for name in sorted(left.keys() | right.keys())
    ]


@router.get("/runs/{rid}/comparison")
def comparison(thread: uuid.UUID, rid: uuid.UUID, against: uuid.UUID):
    after, new = complete(thread, rid)
    before, old = complete(thread, against)
    if before["case_id"] != after["case_id"] or rid == against:
        raise HTTPException(422, "请选择同一案例的两次不同核验")
    return {
        "before": before,
        "after": after,
        "delta": {k: after[k] - before[k] for k in METRICS},
        "vendors": differences("vendor", old["subtotals"], new["subtotals"]),
        "rooms": differences(
            "room",
            {b["room"]: b["seats"] for b in old["batches"]},
            {b["room"]: b["seats"] for b in new["batches"]},
        ),
    }


def yuan(cents):
    return f"{cents // 100}.{cents % 100:02}"


def text_cell(value):
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def csv_data(meta, allocation):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        [
            "申请编号",
            "台账版本",
            "核验运行号",
            "供应商",
            "原始单据",
            "物资或服务",
            "机房",
            "数量",
            "含税单价（元）",
            "行金额（元）",
        ]
    )
    total = 0
    for vendor, items in sorted(allocation["payments"].items()):
        subtotal = 0
        for line in items:
            cost = line["qty"] * line["unit"]
            subtotal += cost
            writer.writerow(
                [
                    meta["case_id"],
                    meta["revision"],
                    meta["run_id"],
                    text_cell(vendor),
                    text_cell(line["doc"]),
                    text_cell(line["item"]),
                    text_cell(line["room"] or "整单"),
                    line["qty"],
                    yuan(line["unit"]),
                    yuan(cost),
                ]
            )
        if subtotal != allocation["subtotals"].get(vendor):
            raise HTTPException(409, "分单行与供应商小计不符")
        total += subtotal
    if total != allocation["total"] or set(allocation["payments"]) != set(allocation["subtotals"]):
        raise HTTPException(409, "逐笔核对的总额与测算记录不符")
    return out.getvalue().encode("utf-8-sig")


@router.get("/runs/{rid}/finance.csv")
def finance(thread: uuid.UUID, rid: uuid.UUID, plan: Literal["proposed", "funded"] = "proposed"):
    meta, allocation = complete(thread, rid)
    title = "财务分单"
    if plan == "funded":
        allocation = allocation.get("funded_plan")
        if allocation is None:
            raise HTTPException(409, "本次核验未生成预算内备选方案")
        title = "预算内备选分单"
    filename = f"{meta['case_id']}-R{meta['revision']}-{title}.csv"
    return Response(
        csv_data(meta, allocation),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename),
            "Cache-Control": "private, no-store",
        },
    )
