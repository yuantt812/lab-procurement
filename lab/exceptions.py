"""Arrival exceptions projected from immutable receipts, with an independent action journal."""

import json
import time
import uuid
from collections import Counter
from contextlib import closing
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from . import operations, runtime


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: uuid.UUID
    expected_version: StrictInt = Field(ge=0)
    action: Literal["claim", "progress", "close"]
    actor: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def require_note(self):
        if self.action != "claim" and not self.note:
            raise ValueError("记录进展须填写处理说明，办结须填写处理结果")
        return self


class Missing(Exception):
    """The requested ticket has no rejected receipt in the given scope."""


def setup():
    with closing(runtime.db()) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS exception_action (
                thread TEXT NOT NULL,
                case_id TEXT NOT NULL,
                source_revision INTEGER NOT NULL,
                version INTEGER NOT NULL,
                request_id TEXT NOT NULL,
                request_json BLOB NOT NULL,
                event_json BLOB NOT NULL,
                PRIMARY KEY (thread, case_id, source_revision, version),
                UNIQUE (thread, case_id, request_id)
            );
        """)


def ticket_id(case, revision):
    return f"YC-{case.removeprefix('LAB-')}-{revision:04d}"


def replay(ticket, entry):
    ticket["history"].append(entry)
    ticket["version"] = entry["version"]
    ticket["updated_at"] = entry["ts"]
    if entry["action"] == "claim":
        ticket["status"] = "working"
        ticket["assignee"] = entry["actor"]
    elif entry["action"] == "close":
        ticket["status"] = "closed"
        ticket["outcome"] = entry["note"]


def read_tickets(db, thread, case, revision=None):
    # A qualifying receipt is itself the opening record. Old and new receipts are
    # immediately visible without a second write or a restart-time backfill.
    scope = (thread, case)
    ledger_filter = "thread=? AND case_id=?"
    actions_filter = ledger_filter
    if revision is not None:
        ledger_filter += " AND revision=?"
        actions_filter += " AND source_revision=?"
        scope += (revision,)
    receipts = db.execute(
        f"SELECT revision, request_id, event_json FROM operations_change WHERE {ledger_filter} "
        "AND json_extract(CAST(event_json AS TEXT),'$.kind')='receipt' "
        "AND json_extract(CAST(event_json AS TEXT),'$.rejected')>0 ORDER BY revision DESC",
        scope,
    ).fetchall()
    if not receipts:
        return []
    base = db.execute(
        "SELECT rows_json FROM operations_base WHERE thread=? AND case_id=?", (thread, case)
    ).fetchone()
    if base is None:
        raise RuntimeError("拒收登记缺少冻结的原始台账")
    documents = {row["doc_id"]: row for row in json.loads(base[0])}
    tickets = {}
    for source_rev, source_id, raw in receipts:
        event = json.loads(raw)
        doc = documents.get(event["doc_id"])
        if not doc or doc["kind"] != "transit":
            raise RuntimeError("拒收登记的原始到货单据无法核对")
        tickets[source_rev] = {
            "id": ticket_id(case, source_rev),
            "case_id": case,
            "source_revision": source_rev,
            "source_request_id": source_id,
            "doc_id": doc["doc_id"],
            "sku": doc["sku"],
            "vendor": doc["vendor"] or None,
            "day": event["day"],
            "received": event["received"],
            "accepted": event["received"] - event["rejected"],
            "rejected": event["rejected"],
            "reason": event["note"],
            "reported_by": event.get("actor"),
            "arrival_notice": event.get("arrival_notice"),
            "project_start": event.get("project_start"),
            "created_at": event["ts"],
            "updated_at": event["ts"],
            "status": "open",
            "assignee": None,
            "version": 0,
            "outcome": None,
            "history": [],
        }
    records = db.execute(
        f"SELECT source_revision, event_json FROM exception_action WHERE {actions_filter} "
        "ORDER BY source_revision, version",
        scope,
    )
    for source_rev, raw in records:
        replay(tickets[source_rev], json.loads(raw))
    return list(tickets.values())


def list_tickets(thread, case):
    with closing(runtime.db()) as db, db:
        db.execute("BEGIN")
        tickets = read_tickets(db, thread, case)
    counts = Counter(t["status"] for t in tickets)
    return {"case_id": case, "counts": {s: counts[s] for s in ("open", "working", "closed")},
            "items": tickets}


def record(thread, case, number, action):
    suffix = number.rsplit("-", 1)[-1]
    if not suffix.isascii() or not suffix.isdecimal() or len(suffix) > 18:
        raise Missing()
    revision = int(suffix)
    if ticket_id(case, revision) != number:
        raise Missing()
    with closing(runtime.db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        tickets = read_tickets(db, thread, case, revision)
        if not tickets:
            raise Missing()
        ticket = tickets[0]
        body = action.model_dump(mode="json")
        encoded = operations.canonical(body)
        previous = db.execute(
            "SELECT source_revision, request_json FROM exception_action "
            "WHERE thread=? AND case_id=? AND request_id=?",
            (thread, case, body["request_id"]),
        ).fetchone()
        if previous:
            if previous[0] != revision or previous[1] != encoded:
                raise operations.Conflict("请求编号已用于其他处理记录")
            return ticket
        if action.expected_version != ticket["version"]:
            raise operations.Conflict("异常单已更新，请刷新后核对最新处理记录")
        status = ticket["status"]
        if status == "closed":
            raise operations.Conflict("此单已办结")
        if action.action == "claim" and status != "open":
            raise operations.Conflict("此单已有经办人")
        if action.action != "claim":
            if status == "open":
                raise operations.Conflict("请先接手异常单")
            if action.actor != ticket["assignee"]:
                raise operations.Conflict("请使用本单已登记的经办人姓名记录处理")
        entry = {
            "version": ticket["version"] + 1,
            "action": action.action,
            "actor": action.actor,
            "note": action.note,
            "ts": time.time(),
            "request_id": body["request_id"],
        }
        db.execute(
            "INSERT INTO exception_action "
            "(thread,case_id,source_revision,version,request_id,request_json,event_json) "
            "VALUES (?,?,?,?,?,?,?)",
            (thread, case, revision, entry["version"], body["request_id"], encoded,
             operations.canonical(entry)),
        )
        replay(ticket, entry)
        return ticket
