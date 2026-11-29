import csv
import io
import json
import os
import re
import sqlite3
import urllib.request
from urllib.parse import urlparse

from . import ledger, operations
from .runtime import CURRENT, DATA, digest

MODELS = {"P2425H": "210-bmgh", "E2425H": "210-bnhs"}
CLAUSES = tuple(f"R{i:02d}" for i in range(1, 6))


def request_json(url, body=None, headers=None, mcp=False):
    request = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body, separators=(",", ":")).encode(),
        headers={
            "User-Agent": "procurement-course/1.0",
            "Content-Type": "application/json",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(request, timeout=15) as result:
        raw = result.read(5_000_001)
    if len(raw) > 5_000_000:
        raise ValueError("响应超出读取上限")
    text = raw.decode("utf8")
    if mcp and text.lstrip().startswith(("event:", "data:", ":")):
        text = next(x[6:] for x in text.splitlines() if x.startswith("data: "))
    return json.loads(text)


def read_ledger():
    run = CURRENT.get()
    rows = operations.read_source(run, run.intent == "stock")
    if not rows:
        raise ValueError("未找到指定申请的台账行")
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=ledger.COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    raw = buf.getvalue().encode()
    run.file("write", "work", "ledger.csv", raw)
    brief = f"{len(rows)} 行，见 work/ledger.csv。首行 {rows[0]['doc_id']}。"
    run.emit(
        "source_result",
        source=os.getenv("DB_PROVIDER", "portable"),
        rows=len(rows),
        full_bytes=len(raw),
        summary_bytes=len(brief.encode()),
        preview=rows[0]["doc_id"],
        case_revision=run.case_snapshot.get("revision", 0),
        case_sha256=digest(operations.canonical(rows)),
    )
    return {"preview": brief, "rows": len(rows)}


def ledger_from_file():
    raw = CURRENT.get().file("read", "work", "ledger.csv")
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    return [{k: int(v) if k in ledger.NUMERIC else v for k, v in row.items()} for row in rows]


def search_results(sku, provider):
    name = (
        f"Dell {sku} monitor Dell official DisplayPort "
        + ("HDMI VGA" if sku == "P2425H" else "VGA")
        + " site:dell.com"
    )
    if provider == "tavily":
        token = os.getenv("TAVILY_API_KEY")
        if not token:
            raise ValueError("缺少 Tavily 凭据")
        answer = request_json(
            "https://api.tavily.com/search",
            {
                "query": name,
                "include_domains": ["dell.com"],
                "max_results": 4,
                "include_raw_content": "markdown",
            },
            {"Authorization": "Bearer " + token},
        )
        return [(r["url"], r.get("raw_content") or r.get("content", "")) for r in answer["results"]]
    if provider != "exa":
        raise ValueError("未知公开检索服务")
    answer = request_json(
        "https://mcp.exa.ai/mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "web_search_exa", "arguments": {"query": name, "numResults": 3}},
        },
        {"Accept": "application/json, text/event-stream"},
        mcp=True,
    )
    docs = []
    for part in answer["result"]["content"]:
        for block in re.split(r"(?m)^Title: ", part.get("text", "")):
            match = re.search(r"(?m)^URL: (https?://\S+)", block)
            if match:
                docs.append((match[1], block))
    return docs


def lookup(sku):
    provider = os.getenv("WEB_PROVIDER", "exa")
    if provider == "snapshot":
        item = json.loads((ledger.ROOT / "data/spec-snapshot.json").read_text())[sku]
        return {**item, "provider": "snapshot"}
    for url, body in search_results(sku, provider):
        loc = urlparse(url)
        if loc.hostname != "www.dell.com" or MODELS[sku] not in loc.path.lower():
            continue
        identity = loc.path + " " + body.split("\n", 1)[0]
        if not re.search(rf"(?<![A-Z0-9]){re.escape(sku)}(?![A-Z0-9])", identity, re.I):
            continue
        # Compare only the device's own Ports section, which excludes accessories and related models.
        match = re.search(
            r"(?im)^\s*#{0,5}\s*Ports\s*$([\s\S]{1,1400}?)^\s*#{0,5}\s*Cables\s*$", body
        )
        if not match:
            continue
        section = match[1]
        if re.search(r"(?m)^\s*(?:\.\.\.|…)\s*$", section):
            continue
        patterns = {"HDMI": r"\bHDMI\b", "DP": r"\b(?:DP|DisplayPort)\b", "VGA": r"\bVGA\b"}
        ports = [key for key, p in patterns.items() if re.search(p, section, re.I)]
        if not ports:
            continue
        snippets = [
            next(
                line.strip(" -")
                for line in section.splitlines()
                if re.search(patterns[p], line, re.I)
            )
            for p in ports
        ]
        return {
            "sku": sku,
            "ports": ports,
            "url": url,
            "excerpt": " | ".join(s.split(" (")[0] for s in snippets),
            "provider": provider,
        }
    raise ValueError(f"{sku} 未检得完整型号对应的厂家接口表")


def rag(path, body=None):
    base = os.getenv("RAGFLOW_BASE_URL", "").rstrip("/")
    key = os.getenv("RAGFLOW_API_KEY")
    if not base or not key:
        raise ValueError("RAGFlow 地址或凭据缺失")
    answer = request_json(base + "/api/v1/" + path, body, {"Authorization": "Bearer " + key})
    if answer.get("code") != 0:
        raise ValueError("RAGFlow 返回业务错误")
    return answer["data"]


def assistants(edition):
    if os.getenv("RULE_PROVIDER", "local") == "local":
        return [{"id": "local-rules", "edition": "V1"}] if edition == "V1" else []
    chat, dataset = os.environ["RAGFLOW_CHAT_ID"], os.environ["RAGFLOW_DATASET_ID"]
    import urllib.parse

    data = rag("chats?" + urllib.parse.urlencode({"id": chat, "page_size": 100}))
    items = data if isinstance(data, list) else data.get("chats", [])
    return [
        dict(id=chat, edition=edition, dataset=dataset)
        for row in items
        if row["id"] == chat and dataset in row.get("dataset_ids", row.get("kb_ids", []))
    ]


def init_rules():
    content = (ledger.ROOT / "data/LAB-RULE-V1.md").read_text(encoding="utf8")
    with sqlite3.connect(DATA / "rules.sqlite") as db:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS clauses USING fts5(edition, code, body)")
        db.execute("DELETE FROM clauses")
        db.executemany(
            "INSERT INTO clauses VALUES (?,?,?)",
            [("V1", line[:3], line) for line in content.splitlines() if re.match(r"R\d\d ", line)],
        )


def retrieve(assistant, edition):
    if assistant["id"] == "local-rules":
        with sqlite3.connect((DATA / "rules.sqlite").as_uri() + "?mode=ro", uri=True) as db:
            rows = db.execute(
                "SELECT code,body FROM clauses WHERE clauses MATCH ? AND edition=? ORDER BY code",
                (" OR ".join(CLAUSES), edition),
            ).fetchall()
        return {key: {"text": line, "ref": f"LAB-RULE-{edition}/{key}"} for key, line in rows}
    data = rag(
        "retrieval",
        {
            "question": "原生直连 调拨 班次 支出 预算 " + " ".join(CLAUSES),
            "dataset_ids": [assistant["dataset"]],
            "page_size": 20,
            "similarity_threshold": 0.1,
        },
    )
    result = {}
    for chunk in data.get("chunks", []):
        if (
            chunk.get("document_keyword", chunk.get("document_name", "")).split(".")[0]
            != f"LAB-RULE-{edition}"
        ):
            continue
        text = chunk.get("content", "")
        for code, body in re.findall(r"(?s)\b(R0[1-5])\s+(.+?)(?=\s*R0[1-5]\s|$)", text):
            result[code] = {
                "text": code + " " + body.strip(),
                "ref": f"{chunk.get('document_id')}/{chunk['id']}#{code}",
            }
    return result
