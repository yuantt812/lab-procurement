"""Session-owned business amendments to a read-only procurement register."""

import json
import os
import sqlite3
import time
from contextlib import closing

import pymysql

from . import ledger, runtime
from .arrival_notices import project_metadata


class Conflict(ValueError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def setup():
    with closing(runtime.db()) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS operations_base (
                thread TEXT NOT NULL, case_id TEXT NOT NULL, provider TEXT NOT NULL,
                rows_json BLOB NOT NULL, PRIMARY KEY (thread, case_id)
            );
            CREATE TABLE IF NOT EXISTS operations_change (
                thread TEXT NOT NULL, case_id TEXT NOT NULL, revision INTEGER NOT NULL,
                request_id TEXT NOT NULL, request_json BLOB NOT NULL, event_json BLOB NOT NULL,
                PRIMARY KEY (thread, case_id, revision), UNIQUE (thread, case_id, request_id)
            );
        """)


def stock_rows(rows):
    return [r for r in rows if r["kind"] in ("stock", "transit") and r["sku"] in ("E2425H", "P2425H")]


def project(rows, event):
    """Apply one validated event in order, preserving the effective CSV schema."""
    target = next((r for r in rows if r["doc_id"] == event["doc_id"]), None)
    if target is None:
        raise ValueError("目标单据不存在")
    kind = event["kind"]
    filters = {"budget": "request", "demand": "room", "quote_day": "offer", "receipt": "transit", "quota": "quota"}
    if target["kind"] != filters[kind]:
        raise ValueError("变更类型与所选单据不符")
    if kind == "receipt":
        received, rejected, day = (event[k] for k in ("received", "rejected", "day"))
        if not 0 < received <= target["qty"] or not 0 <= rejected <= received:
            raise ValueError("实收数须在尚未到货数量之内，拒收数不能超过实收数")
        before = f"待到货 {target['qty']}"
        target["qty"] -= received
        # An overdue balance has no confirmed new delivery date until further goods arrive.
        if day >= target["day_no"]:
            target["locked_qty"] = target["qty"]
        else:
            target["locked_qty"] = min(target["qty"], target["locked_qty"])
        accepted = received - rejected
        if accepted:
            lot_id = f"RC-{event['revision']:04d}"
            if any(r["doc_id"] == lot_id for r in rows):
                raise ValueError("验收入库单号与已有单据冲突")
            rows.append(dict(target, doc_id=lot_id, kind="stock", qty=accepted, locked_qty=0, day_no=day))
        return before, f"D+{day} 合格 {accepted}、拒收 {rejected}、待到货 {target['qty']}"
    column = {"budget": "price_cents", "demand": "qty", "quote_day": "day_no", "quota": "qty"}[kind]
    old, new = target[column], event["value"]
    if old == new:
        raise ValueError("新值与当前台账相同")
    target[column] = new
    if kind == "demand":
        requests = [r for r in rows if r["kind"] == "request"]
        if len(requests) != 1:
            raise ValueError("申请单无法唯一确定")
        requests[0]["qty"] = sum(r["qty"] for r in rows if r["kind"] == "room")
    if kind == "budget":
        return f"{old / 100:,.2f} 元", f"{new / 100:,.2f} 元"
    if kind == "quote_day":
        return f"D+{old}", f"D+{new}"
    if kind == "quota":
        return f"{old} 台", f"{new} 台"
    return f"{old} 个工位", f"{new} 个工位"


def freeze(thread, case, db=None):
    """Pin the business revision without opening a specialist's data source."""
    if db is None:
        with closing(runtime.db()) as conn, conn:
            conn.execute("BEGIN")
            return freeze(thread, case, conn)
    pair = (thread, case)
    base = db.execute("SELECT * FROM operations_base WHERE thread=? AND case_id=?", pair).fetchone()
    changes = db.execute(
        "SELECT event_json FROM operations_change WHERE thread=? AND case_id=? ORDER BY revision", pair
    )
    history = [json.loads(row[0]) for row in changes]
    manifest = {"case_id": case, "revision": len(history), "history": history}
    if base:
        rows = json.loads(base["rows_json"])
        manifest.update(
            provider=base["provider"],
            base_sha256=runtime.digest(canonical(rows)),
            base_stock_sha256=runtime.digest(canonical(stock_rows(rows))),
        )
    return manifest


def ensure_base(thread, case):
    pair = (thread, case)
    with closing(runtime.db()) as db:
        if db.execute("SELECT 1 FROM operations_base WHERE thread=? AND case_id=?", pair).fetchone():
            return
    # Do not hold an audit-log write lock while a remote register responds.
    provider = os.getenv("DB_PROVIDER", "portable")
    rows = ledger.fetch(runtime.DATA, case, False)
    if not rows:
        raise ValueError("未找到案例基线")
    with closing(runtime.db()) as db, db:
        db.execute("INSERT OR IGNORE INTO operations_base VALUES (?,?,?,?)", (*pair, provider, canonical(rows)))


def effective(rows, history, stock_only=False):
    for event in history:
        if stock_only and event["kind"] != "receipt":
            continue
        if stock_only and not any(r["doc_id"] == event["doc_id"] for r in rows):
            # The filtered inventory query omits cables and other materials.
            continue
        project(rows, event)
    return sorted(rows, key=lambda row: row["doc_id"])


def read_source(run, stock_only):
    pinned = run.case_snapshot
    try:
        rows = ledger.fetch(runtime.DATA, run.case, stock_only)
    except (sqlite3.Error, pymysql.MySQLError) as exc:
        raise ValueError("未取得数据库原始台账") from exc
    hash_key = "base_stock_sha256" if stock_only else "base_sha256"
    if pinned.get(hash_key):
        if os.getenv("DB_PROVIDER", "portable") != pinned["provider"] or runtime.digest(canonical(rows)) != pinned[hash_key]:
            raise ValueError("本次申请的原始数据源与冻结基线不符，请核对后再运行")
    return effective(rows, pinned.get("history", []), stock_only)


def state(thread, case, change=None):
    ensure_base(thread, case)
    with closing(runtime.db()) as db, db:
        db.execute("BEGIN IMMEDIATE" if change else "BEGIN")
        base = db.execute(
            "SELECT rows_json FROM operations_base WHERE thread=? AND case_id=?", (thread, case)
        ).fetchone()
        rows = json.loads(base[0])
        snapshot = freeze(thread, case, db)
        history = snapshot["history"]
        rows = effective(rows, history)
        if change is not None:
            previous = db.execute(
                "SELECT request_json FROM operations_change WHERE thread=? AND case_id=? AND request_id=?",
                (thread, case, change["request_id"]),
            ).fetchone()
            if previous:
                if previous[0] != canonical(change):
                    raise Conflict("同一请求编号已用于其他变更")
            else:
                if change["expected_revision"] != len(history):
                    raise Conflict(f"台账已更新至 R{len(history)}，请刷新后重试")
                event = {k: v for k, v in change.items() if k != "expected_revision"}
                if event["kind"] == "receipt":
                    metadata = project_metadata(case)
                    event["project_start"] = metadata["project_start"]
                    event["arrival_notice"] = metadata["arrival_notices"].get(event["doc_id"])
                if event["kind"] == "receipt" and any(
                    e["kind"] == "receipt" and e["doc_id"] == event["doc_id"] and e["day"] > event["day"] for e in history
                ):
                    raise ValueError("本批签收日期早于同一单据的上一笔实收")
                revision = len(history) + 1
                event.update(revision=revision, ts=time.time())
                before, after = project(rows, event)
                event.update(before=before, after=after)
                db.execute(
                    "INSERT INTO operations_change VALUES (?,?,?,?,?,?)",
                    (thread, case, revision, change["request_id"], canonical(change), canonical(event)),
                )
                history.append(event)
                snapshot["revision"] = revision
        rows.sort(key=lambda row: row["doc_id"])
        return {**snapshot, "rows": rows, "sha256": runtime.digest(canonical(rows))}
