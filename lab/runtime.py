import hashlib
import json
import os
import sqlite3
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from .ledger import ROOT

load_dotenv(ROOT / ".env")
DATA = Path(os.getenv("DATA_DIR", ROOT / "var")).resolve()
CURRENT = ContextVar("procurement_run")
PARENT = ContextVar("parent_call", default="root")
SIGNALS = {}


def db():
    conn = sqlite3.connect(DATA / "progress.sqlite", timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def setup():
    DATA.mkdir(parents=True, exist_ok=True)
    with closing(db()) as conn:
        conn.executescript("""PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, thread TEXT NOT NULL, question TEXT NOT NULL, state TEXT NOT NULL, ts REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS events(run TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(run,seq));""")
        interrupted = list(conn.execute("SELECT id FROM runs WHERE state IN ('running','queued')"))
    for row in interrupted:
        append(
            row["id"],
            "task_result",
            {
                "state": "interrupted",
                "answer": "服务在执行期间重启。历史记录已保留，请重新提交本次任务。",
            },
        )


def append(run, kind, payload):
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        seq = conn.execute(
            "SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE run=?", (run,)
        ).fetchone()[0]
        event = {"seq": seq, "run_id": run, "event": kind, "ts": time.time(), **payload}
        conn.execute(
            "INSERT INTO events VALUES (?,?,?)", (run, seq, json.dumps(event, ensure_ascii=False))
        )
        if kind in ("session_created", "task_result"):
            conn.execute(
                "UPDATE runs SET state=? WHERE id=?", (payload.get("state", "running"), run)
            )
    signal = SIGNALS.get(run)
    if signal:
        loop, wake = signal
        loop.call_soon_threadsafe(wake.set)
    return event


def events_after(run, seq):
    with closing(db()) as conn:
        return [
            json.loads(row[0])
            for row in conn.execute(
                "SELECT payload FROM events WHERE run=? AND seq>? ORDER BY seq LIMIT 96", (run, seq)
            )
        ]


def new_run(thread, question):
    run = str(uuid.uuid4())
    with closing(db()) as conn, conn:
        conn.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?)", (run, thread, question, "queued", time.time())
        )
    return run


def get_run(run):
    with closing(db()) as conn:
        row = conn.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
        return dict(row) if row else None


def safe_child(directory, name):
    if (
        not name
        or name.startswith(".")
        or "/" in name
        or "\\" in name
        or len(name) > 96
        or any(ord(c) < 32 for c in name)
    ):
        raise ValueError("文件名无效")
    result = directory / name
    if result.is_symlink() or result.resolve().parent != directory.resolve():
        raise ValueError("文件超出会话目录")
    return result


def note_name(path):
    """Use one extension for storage and for matching a case note to its default."""
    if path.suffix.casefold() != ".txt":
        raise ValueError("仅接收 UTF-8 文本备注")
    return path.with_suffix(".txt").name


def note_files(folder):
    # Older versions stored the original suffix. Prefer a newer canonical upload
    # when both names exist, including on a case-sensitive file system.
    result = {}
    for path in sorted(folder.glob("*")):
        if path.name.startswith(".") or path.is_symlink() or not path.is_file():
            continue
        try:
            key = note_name(path)
        except ValueError:
            continue
        if key not in result or path.name == key:
            result[key] = path
    return result


def output_manifest(run):
    """Only publish writes preceding the successful terminal event."""
    result = {}
    with closing(db()) as conn:
        for row in conn.execute(
            "SELECT payload FROM events WHERE run=? AND "
            "json_extract(payload,'$.event') IN ('file_write','task_result') ORDER BY seq", (run,)
        ):
            item = json.loads(row[0])
            if item["event"] == "task_result":
                return result if item["state"] == "done" else {}
            if item["area"] == "output" and item["name"].endswith(".md"):
                result[item["name"]] = item
    return {}


def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        staged.write(content)
    os.replace(staged.name, path)


def digest(content):
    return hashlib.sha256(content).hexdigest()


@dataclass
class Run:
    thread_id: str
    run_id: str
    case: str
    question: str
    root: Path
    backend: object = None
    intent: str = ""
    skills: dict = field(default_factory=dict)
    attempts: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)
    final: str = ""
    case_snapshot: dict = field(default_factory=dict)

    def emit(self, kind, **payload):
        return append(
            self.run_id, kind, {"thread_id": self.thread_id, "parent_id": PARENT.get(), **payload}
        )

    def file(self, op, area, name, content=None):
        path = safe_child(self.root / area, name)
        if op == "write":
            atomic(path, content)
        elif area == "work" and self.backend is not None:
            entry = self.backend.download_files(["/" + name])[0]
            if entry.error or entry.content is None:
                raise ValueError("本次运行的证据文件无法读取")
            content = entry.content
        else:
            content = path.read_bytes()
        self.emit("file_" + op, area=area, name=name, bytes=len(content), sha256=digest(content))
        return content


@contextmanager
def scope(run):
    token = CURRENT.set(run)
    try:
        yield run
    finally:
        CURRENT.reset(token)


@contextmanager
def call(kind, name, **details):
    run = CURRENT.get()
    cid = uuid.uuid4().hex[:12]
    run.emit(kind, name=name, call_id=cid, **details)
    parent = PARENT.set(cid)
    try:
        yield cid
    except Exception as exc:
        run.emit("call_end", name=name, call_id=cid, ok=False, error=type(exc).__name__)
        raise
    else:
        run.emit("call_end", name=name, call_id=cid, ok=True)
    finally:
        PARENT.reset(parent)
