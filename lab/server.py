import asyncio
import os
import re
import sqlite3
import uuid
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import quote

import pymysql
from fastapi import FastAPI, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from . import exceptions, ledger, operations, runtime, sources
from .agents import execute
from .arrival_notices import BUSINESS_DAY, project_metadata
from .finance import router as finance_router
from .receipts import router as receipts_router
from .routing import scope_of

JOBS = set()


@asynccontextmanager
async def lifespan(app):
    runtime.setup()
    operations.setup()
    exceptions.setup()
    if os.getenv("DB_PROVIDER", "portable") == "portable":
        ledger.init_db(runtime.DATA)
    if os.getenv("RULE_PROVIDER", "local") == "local":
        sources.init_rules()
    yield
    if JOBS:
        await asyncio.gather(*JOBS, return_exceptions=True)


app = FastAPI(title="机房采购核验", lifespan=lifespan)
app.include_router(finance_router)
app.include_router(receipts_router)
app.mount("/static", StaticFiles(directory=ledger.ROOT / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(ledger.ROOT / "static/index.html")


@app.get("/api/config")
def config():
    return {
        key: os.getenv(key, default)
        for key, default in [
            ("ROUTER_PROVIDER", "rules"),
            ("DB_PROVIDER", "portable"),
            ("WEB_PROVIDER", "exa"),
            ("RULE_PROVIDER", "local"),
        ]
    }


@app.post("/api/sessions", status_code=201)
def session():
    thread = str(uuid.uuid4())
    (runtime.DATA / "sessions" / thread / "uploads").mkdir(parents=True)
    return {"thread_id": thread}


def session_dir(thread):
    folder = runtime.DATA / "sessions" / str(thread)
    if not folder.is_dir():
        raise HTTPException(404, "会话不存在")
    return folder


@app.get("/api/cases")
def cases():
    return [project_metadata(case) for case in ledger.CASES]


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: uuid.UUID
    expected_revision: StrictInt = Field(ge=0)
    kind: Literal["budget", "demand", "quote_day", "receipt", "quota"]
    doc_id: str = Field(min_length=1, max_length=40)
    note: str = Field(min_length=1, max_length=240)
    actor: str | None = Field(default=None, min_length=1, max_length=40)
    calendar_mode: Literal["teaching_fixed"] | None = None
    value: StrictInt | None = Field(default=None, ge=0, le=10_000_000_000)
    received: StrictInt | None = Field(default=None, ge=1)
    rejected: StrictInt | None = Field(default=None, ge=0)
    day: StrictInt | None = Field(default=None, ge=0, le=365)

    @model_validator(mode="after")
    def require_fields(self):
        receipt_fields = (self.received, self.rejected, self.day)
        if self.kind == "receipt":
            if self.value is not None or None in receipt_fields:
                raise ValueError("实收登记需要实收数、拒收数和签收日期")
            if self.calendar_mode and self.rejected and not self.actor:
                raise ValueError("请填写本次拒收的现场经办人")
        else:
            if self.value is None or any(v is not None for v in receipt_fields):
                raise ValueError("变更需要填写一个新值")
            if self.kind == "quote_day" and self.value > 365:
                raise ValueError("到货日期须在 D+0 至 D+365 之间")
            if self.kind == "demand" and self.value > 10_000:
                raise ValueError("单房需求不能超过 10,000 个工位")
            if self.kind == "quota" and self.value > 10_000:
                raise ValueError("单批显示器配额不能超过 10,000 台")
        return self


def require_case(thread, case):
    session_dir(thread)
    if case not in ledger.CASES:
        raise HTTPException(404, "案例不存在")


def operation_state(thread, case, change=None):
    require_case(thread, case)
    try:
        if change and change["kind"] == "receipt" and change.get("calendar_mode"):
            # Pre-calendar sessions may already contain signed receipts after the
            # teaching date. Their recorded business horizon stays available.
            history = operations.freeze(str(thread), case)["history"]
            horizon = max([BUSINESS_DAY] + [e["day"] for e in history if e["kind"] == "receipt"])
            if change["day"] > horizon:
                raise ValueError(f"签收日不能晚于本案已知业务日 D+{horizon}")
        return operations.state(str(thread), case, change)
    except operations.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (sqlite3.Error, pymysql.MySQLError) as exc:
        raise HTTPException(503, "无法读取本案例的台账服务") from exc


@app.get("/api/sessions/{thread}/cases/{case}")
def case_state(thread: uuid.UUID, case: str):
    return operation_state(thread, case)


@app.post("/api/sessions/{thread}/cases/{case}/changes")
def amend_case(thread: uuid.UUID, case: str, change: Change):
    return operation_state(thread, case, change.model_dump(mode="json", exclude_none=True))


@app.get("/api/sessions/{thread}/cases/{case}/exceptions")
def arrival_exceptions(thread: uuid.UUID, case: str):
    require_case(thread, case)
    return exceptions.list_tickets(str(thread), case)


@app.post("/api/sessions/{thread}/cases/{case}/exceptions/{number}/actions")
def act_on_exception(thread: uuid.UUID, case: str, number: str, action: exceptions.Action):
    require_case(thread, case)
    try:
        return exceptions.record(str(thread), case, number, action)
    except exceptions.Missing as exc:
        raise HTTPException(404, "本项目没有此异常单") from exc
    except operations.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/sessions/{thread}/uploads", status_code=201)
async def upload(thread: uuid.UUID, file: UploadFile, case_id: str | None = None):
    folder = session_dir(thread) / "uploads"
    if case_id is not None:
        if case_id not in ledger.CASES:
            raise HTTPException(404, "案例不存在")
        folder = folder / case_id
    try:
        supplied = runtime.safe_child(folder, file.filename or "")
        path = runtime.safe_child(folder, runtime.note_name(supplied))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    content = await file.read(65537)
    if len(content) > 65536:
        raise HTTPException(413, "备注超过 64 KiB")
    try:
        content.decode("utf8")
    except UnicodeError as exc:
        raise HTTPException(400, "请使用 UTF-8 编码") from exc
    runtime.atomic(path, content)
    return {"name": path.name, "sha256": runtime.digest(content), "case_id": case_id}


class Input(BaseModel):
    question: str = Field(min_length=2, max_length=1800)
    case_id: str | None = Field(default=None, min_length=1, max_length=12)


async def background(run):
    with runtime.scope(run):
        run.emit("session_created", case=run.case, case_revision=run.case_snapshot["revision"], providers=config())
        try:
            # to_thread copies ContextVars, and the WebSocket stays on the event loop.
            answer = await asyncio.to_thread(execute, run)
            run.emit("task_result", state="done", answer=answer)
        except Exception as exc:
            import logging

            logging.getLogger("uvicorn.error").exception("Run failed %s", run.run_id)
            run.emit(
                "task_result",
                state="failed",
                answer="运行失败：" + type(exc).__name__ + "。请检查已选数据源和模型的运行日志。",
            )
        finally:
            runtime.SIGNALS.pop(run.run_id, None)


@app.post("/api/sessions/{thread}/runs", status_code=202)
async def submit(thread: uuid.UUID, body: Input):
    folder = session_dir(thread)
    q = body.question.strip()
    if len(q) < 2:
        raise HTTPException(422, "请输入任务")
    named = {m.upper() for m in re.findall(r"\bLAB-\d+\b", q, re.I | re.ASCII)}
    if len(named) > 1 or (body.case_id and named and body.case_id.upper() not in named):
        raise HTTPException(422, "问题中的案例编号与选中案例不一致")
    case = body.case_id.upper() if body.case_id else next(iter(named), "LAB-001")
    if case not in ledger.CASES:
        raise HTTPException(404, "案例不存在")
    intent = scope_of(q).intent
    try:
        snapshot = await asyncio.to_thread(operations.pin_submission, str(thread), case, intent)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (sqlite3.Error, pymysql.MySQLError) as exc:
        raise HTTPException(503, "无法固定本案例的台账基线，请稍后重试") from exc
    rid = runtime.new_run(str(thread), q)
    root = folder / "runs" / rid
    for area in ("input", "work", "output"):
        (root / area).mkdir(parents=True)
    run = runtime.Run(str(thread), rid, case, q, root, case_snapshot=snapshot)
    run.file("write", "input", "case-revision.json", operations.canonical(snapshot))
    uploads = folder / "uploads"
    notes = runtime.note_files(uploads)
    notes.update(runtime.note_files(uploads / case))
    for name, path in sorted(notes.items()):
        run.file("write", "input", name, path.read_bytes())
    runtime.SIGNALS[rid] = (asyncio.get_running_loop(), asyncio.Event())
    job = asyncio.create_task(background(run))
    JOBS.add(job)
    job.add_done_callback(JOBS.discard)
    return {"run_id": rid, "thread_id": str(thread), "case": case, "case_revision": snapshot["revision"]}


def owned(thread, rid):
    row = runtime.get_run(str(rid))
    if not row or row["thread"] != str(thread):
        raise HTTPException(404, "运行不存在")
    return row


@app.get("/api/sessions/{thread}/runs/{rid}")
def info(thread: uuid.UUID, rid: uuid.UUID):
    return owned(thread, rid)


def verified_output(folder, name, record):
    try:
        path = runtime.safe_child(folder, name)
        body = path.read_bytes()
    except (OSError, ValueError):
        return None
    if len(body) != record["bytes"] or runtime.digest(body) != record["sha256"]:
        return None
    return body


@app.get("/api/sessions/{thread}/runs/{rid}/files")
def files(thread: uuid.UUID, rid: uuid.UUID):
    if owned(thread, rid)["state"] != "done":
        return []
    folder = session_dir(thread) / "runs" / str(rid) / "output"
    return [
        {"name": name, "bytes": record["bytes"], "sha256": record["sha256"]}
        for name, record in sorted(runtime.output_manifest(str(rid)).items())
        if verified_output(folder, name, record) is not None
    ]


@app.get("/api/sessions/{thread}/runs/{rid}/files/{name}")
def download(thread: uuid.UUID, rid: uuid.UUID, name: str):
    if owned(thread, rid)["state"] != "done":
        raise HTTPException(409, "核验没有成功结束，不能下载文件")
    record = runtime.output_manifest(str(rid)).get(name)
    if record is None:
        raise HTTPException(404, "交付文件不存在")
    folder = session_dir(thread) / "runs" / str(rid) / "output"
    body = verified_output(folder, name, record)
    if body is None:
        raise HTTPException(409, "交付文件缺失或与写入摘要不一致，请重新核验")
    # Send the verified bytes, even if another process later replaces the path.
    return Response(body, media_type="text/markdown", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe=""),
        "Cache-Control": "no-store",
    })


@app.websocket("/ws/{thread}/{rid}")
async def stream(ws: WebSocket, thread: uuid.UUID, rid: uuid.UUID, after: int = Query(0, ge=0)):
    try:
        owned(thread, rid)
    except HTTPException:
        await ws.close(code=1008)
        return
    await ws.accept()
    cursor = after
    run = str(rid)
    try:
        while True:
            signal = runtime.SIGNALS.get(run)
            if signal:
                signal[1].clear()
            batch = runtime.events_after(run, cursor)
            for item in batch:
                await ws.send_json(item)
                cursor = item["seq"]
                if item["event"] == "task_result":
                    await ws.close()
                    return
            if batch:
                continue
            if not signal and runtime.get_run(run)["state"] in ("done", "failed", "interrupted"):
                await ws.close()
                return
            if signal:
                try:
                    await asyncio.wait_for(signal[1].wait(), 1.0)
                except TimeoutError:
                    pass
            else:
                await asyncio.sleep(0.1)
    except (WebSocketDisconnect, RuntimeError, OSError):
        return
