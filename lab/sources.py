import csv
import io
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import nullcontext
from urllib.parse import urlparse

from . import catalog, ledger, operations, policy
from .routing import split_request
from .runtime import CURRENT, DATA, digest

MODELS = {"P2425H": "210-bmgh", "E2425H": "210-bnhs"}
PRODUCT_URLS = {
    "P2425H": "https://www.dell.com/en-us/shop/dell-pro-24-plus-monitor-p2425h/apd/210-bmgh/monitors-monitor-accessories",
    "E2425H": "https://www.dell.com/en-us/shop/dell-24-monitor-e2425h/apd/210-bnhs/monitors-monitor-accessories",
}
CLAUSES = policy.CLAUSES
_PUBLIC_BATCH = threading.Lock()


def request_json(url, body=None, headers=None, mcp=False):
    request = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body, separators=(",", ":")).encode(),
        headers={
            "User-Agent": "procurement-course/1.0",
            "Content-Type": "application/json",
        },
    )
    for name, value in (headers or {}).items():
        request.add_unredirected_header(name, value)
    # Local model and knowledge base requests must stay on the loopback interface.
    if urlparse(url).hostname in {"127.0.0.1", "localhost", "::1"}:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    else:
        opener = urllib.request.build_opener()
    with opener.open(request, timeout=30) as result:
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


def tavily(operation, parameters):
    """One real provider request. Only a missing key selects official keyless access."""
    key = os.getenv("TAVILY_API_KEY", "").strip()
    headers = {"Authorization": "Bearer " + key} if key else {"X-Tavily-Access-Mode": "keyless"}
    run = CURRENT.get(None)
    try:
        answer = request_json("https://api.tavily.com/" + operation, parameters, headers)
    except urllib.error.HTTPError as exc:
        if run and exc.code == 429:
            retry = exc.headers.get("Retry-After", "")
            delay = int(retry) if retry.isdigit() else 60
            run.skills["_tavily_until"] = time.monotonic() + max(1, delay)
            run.skills["_tavily_delay"] = delay
            run.emit("rate_limited", source="tavily", retry_after=delay)
        raise
    if not isinstance(answer, dict) or not isinstance(answer.get("results"), list):
        raise ValueError("Tavily 未返回结果列表")
    items = [
        (r["url"], r.get("raw_content") or "")
        for r in answer["results"]
        if isinstance(r, dict)
        and isinstance(r.get("url"), str)
        and isinstance(r.get("raw_content"), str)
    ]
    if run:
        run.skills.setdefault("_tavily_requests", []).append(
            {"operation": operation, "id": answer.get("request_id")}
        )
        run.emit(
            "source_result",
            source="tavily",
            operation=operation,
            request_id=answer.get("request_id"),
            results=len(items),
            access="key" if key else "keyless",
            query=parameters.get("query"),
            urls=parameters.get("urls", []),
        )
    return items


def parse_spec(sku, url, body, method):
    """Require a matching US part, a full model token and a bounded port list."""
    loc = urlparse(url)
    if loc.scheme != "https" or loc.netloc.lower() != "www.dell.com":
        return None
    if MODELS[sku] not in loc.path.lower().split("/"):
        return None
    title = body.lstrip().split("\n", 1)[0]
    token = rf"(?<![A-Z0-9]){re.escape(sku)}(?![A-Z0-9])"
    if not re.search(token, loc.path + " " + title, re.I):
        return None
    if any(model.upper() != sku for model in re.findall(r"\b[PE]24\d{2}[A-Z]+\b", title, re.I)):
        return None
    match = re.search(
        r"(?im)^[ \t]*#{0,6}[ \t]*Ports[ \t]*\r?$([\s\S]{1,1600}?)"
        r"^[ \t]*#{0,6}[ \t]*(?:Included )?Cables(?: Included)?[ \t]*\r?$",
        body,
    )
    if match:
        section = match[1]
    elif method == "extract" and re.search(rf"\bDell part\s+{MODELS[sku]}\b", body, re.I):
        # Tavily Extract sometimes removes headings. Dell lists numbered inputs
        # between the stand adjustments and the first supplied power cable.
        match = re.search(
            r"(?im)^(?:Height, Tilt, Swivel, Pivot|Tilt)\s*$([\s\S]{1,1200}?)"
            r"^[ \t*-]*1\s*x\s*Power (?:cord|cable)\b",
            body,
        )
        if not match:
            return None
        section = match[1]
    else:
        return None
    if re.search(r"(?m)^\s*(?:\.\.\.|…)\s*$", section):
        return None
    lines = [
        line.strip(" \t-*")
        for line in section.splitlines()
        if not re.search(r"\b(?:cables?|adapters?|converters?)\b", line, re.I)
    ]
    patterns = {"HDMI": r"HDMI", "DP": r"(?:DP|DisplayPort)", "VGA": r"VGA"}
    quotes = {}
    for port, pattern in patterns.items():
        for line in lines:
            if re.match(rf"^(?:(?:One|\d+\s*x)\s+)?{pattern}\b", line, re.I):
                quotes[port] = line.split(" (")[0][:88]
                break
    # The reviewed catalog is a guard against incomplete or changed tables.
    # It must never supply a missing port, even in a partial provider response.
    baseline = json.loads((ledger.ROOT / "data/spec-snapshot.json").read_text())[sku]
    if not quotes or set(quotes) != set(baseline["ports"]):
        return None
    return {
        "sku": sku,
        "ports": list(quotes),
        "url": loc._replace(query="", fragment="").geturl(),
        "excerpt": " | ".join(quotes.values()),
        "method": method,
        "section_sha256": digest(section.encode("utf8")),
    }


def target_models(run):
    """A specification question can target one product. A purchase needs the full catalog."""
    if run.intent == "web":
        text, _ = split_request(run.question)
        requested = [sku for sku in MODELS if re.search(rf"\b{sku}\b", text, re.I | re.ASCII)]
        if requested:
            return requested
    return list(MODELS)


def tavily_specs(sku):
    """Batch both products, with optional, explicitly disclosed reuse of public data."""
    run = CURRENT.get(None)
    attempt = run.attempts.get("web", 1) if run else 1
    key = ("tavily", attempt)
    if run and key in run.skills:
        return run.skills[key]
    if run:
        wait = run.skills.get("_tavily_until", 0) - time.monotonic()
        if wait > 65:
            raise ValueError("Tavily 限流，稍后再试")
        if wait > 0:
            time.sleep(wait + 0.2)
    targets = [sku]
    if run:
        targets += [s for s in target_models(run) if s != sku and s not in run.skills.get("web", {})]
    # Do not let simultaneous keyless sessions spend each other's second request
    # (Extract). The lock protects only the network batch, never the cooldown.
    ttl = min(86400, max(0, int(os.getenv("TAVILY_CACHE_SECONDS") or "0"))) if run else 0
    lock = _PUBLIC_BATCH if ttl or not os.getenv("TAVILY_API_KEY", "").strip() else nullcontext()
    with lock:
        cache = DATA / "public" / "tavily-dell.json"
        cached = None
        if ttl:
            baseline = json.loads((ledger.ROOT / "data/spec-snapshot.json").read_text())
            cached = catalog.read(cache, ttl, MODELS, baseline)
        if cached:
            captured = cached["captured_at"]
            run.emit(
                "source_result",
                source="tavily",
                operation="cache_hit",
                captured_at=captured,
                requests=cached["requests"],
                ttl=ttl,
            )
            found = {k: dict(v, cached_at=captured) for k, v in cached["products"].items()}
        else:
            if run:
                run.skills["_tavily_requests"] = []
            found = _tavily_batch(targets)
            if ttl and set(found) == set(MODELS):
                try:
                    catalog.store(cache, found, run.skills["_tavily_requests"])
                except OSError:
                    run.emit("cache_write_error", source="tavily")
    if run:
        run.skills[key] = found
    return found


def _tavily_batch(targets):
    pages = tavily(
        "search",
        {
            "query": "Dell "
            + " ".join(targets)
            + " monitor Dell official DisplayPort HDMI VGA site:dell.com",
            "include_domains": ["dell.com"],
            "max_results": 6,
            "include_raw_content": "markdown",
        },
    )
    found = {}

    def collect(pages, method):
        for target in targets:
            for url, body in pages:
                record = parse_spec(target, url, body, method)
                if record:
                    found.setdefault(target, record)
                    break

    collect(pages, "search")
    unresolved = [s for s in targets if s not in found]
    if unresolved:
        # This list contains only source URLs. All excerpts come from this request.
        urls = [PRODUCT_URLS[s] for s in unresolved]
        collect(tavily("extract", {"urls": urls, "format": "markdown"}), "extract")
    return found


def lookup(sku):
    if sku not in MODELS:
        raise ValueError("未登记的设备型号")
    provider = os.getenv("WEB_PROVIDER", "exa")
    if provider == "snapshot":
        item = json.loads((ledger.ROOT / "data/spec-snapshot.json").read_text())[sku]
        return {**item, "provider": "snapshot"}
    if provider == "tavily":
        item = tavily_specs(sku).get(sku)
    else:
        item = next(
            (
                proof
                for url, body in search_results(sku, provider)
                if (proof := parse_spec(sku, url, body, "search"))
            ),
            None,
        )
    if not item:
        raise ValueError(f"{sku} 未取得与登记货号和接口清单一致的厂家证据")
    return {**item, "provider": provider}


def rag(path, body=None):
    base = os.getenv("RAGFLOW_BASE_URL", "").rstrip("/")
    key = os.getenv("RAGFLOW_API_KEY")
    if not base or not key:
        raise ValueError("RAGFlow 地址或凭据缺失")
    if base.endswith("/api/v1"):
        base = base[:-7]
    answer = request_json(base + "/api/v1/" + path, body, {"Authorization": "Bearer " + key})
    if not isinstance(answer, dict) or answer.get("code") != 0 or "data" not in answer:
        raise ValueError("RAGFlow 返回业务错误")
    return answer["data"]


def assistants(edition):
    provider = os.getenv("RULE_PROVIDER", "local")
    if provider == "local":
        return [{"id": "local-rules", "edition": "V1"}] if edition == "V1" else []
    if provider != "ragflow":
        raise ValueError("未知制度检索服务")
    chat = os.getenv("RAGFLOW_CHAT_ID", "")
    dataset = os.getenv("RAGFLOW_DATASET_ID", "")
    if not chat or not dataset:
        raise ValueError("缺少 RAGFlow 助手或数据集编号")
    import urllib.parse

    data = rag("chats?" + urllib.parse.urlencode({"id": chat, "page_size": 100}))
    items = data.get("chats", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("RAGFlow 助手列表格式异常")
    return [
        dict(id=chat, edition=edition, dataset=dataset)
        for row in items
        if isinstance(row, dict)
        and row.get("id") == chat
        and isinstance(ids := row.get("dataset_ids", row.get("kb_ids")), list)
        and dataset in ids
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


def remember_clause(result, code, item):
    previous = result.get(code)
    if not previous:
        result[code] = item
    elif policy.fingerprint(previous["text"]) != policy.fingerprint(item["text"]):
        # Never let the order of two conflicting hits decide the policy.
        previous["conflict"] = True
        previous["conflicting_ref"] = item["ref"]
        previous["conflicting_text"] = item["text"]


def retrieve(assistant, edition):
    if assistant.get("edition") != edition:
        raise ValueError("助手与本次申请的制度版本不符")
    result = {}
    if assistant["id"] == "local-rules" and os.getenv("RULE_PROVIDER", "local") == "local":
        with sqlite3.connect((DATA / "rules.sqlite").as_uri() + "?mode=ro", uri=True) as db:
            rows = db.execute(
                "SELECT code,body FROM clauses WHERE clauses MATCH ? AND edition=? ORDER BY code",
                (" OR ".join(CLAUSES), edition),
            ).fetchall()
        for key, line in rows:
            remember_clause(result, key, {"text": line, "ref": f"LAB-RULE-{edition}/{key}"})
        return result
    data = rag(
        "retrieval",
        {
            "question": "原生直连 调拨 班次 支出 预算 " + " ".join(CLAUSES),
            "dataset_ids": [assistant["dataset"]],
            "page_size": 20,
            "similarity_threshold": 0.1,
        },
    )
    if not isinstance(data, dict) or not isinstance(data.get("chunks"), list):
        raise ValueError("RAGFlow 检索结果格式异常")
    for chunk in data["chunks"]:
        if not isinstance(chunk, dict):
            continue
        document = chunk.get("document_keyword") or chunk.get("document_name")
        if document != f"LAB-RULE-{edition}.md":
            continue
        dataset = chunk.get("dataset_id") or chunk.get("kb_id")
        if dataset and dataset != assistant["dataset"]:
            continue
        doc_id, chunk_id = chunk.get("document_id"), chunk.get("id")
        if not all(isinstance(v, str) and re.fullmatch(r"[\w.-]+", v) for v in (doc_id, chunk_id)):
            continue
        text = chunk.get("content", "")
        if not isinstance(text, str):
            continue
        scores = {
            k: chunk[k]
            for k in ("similarity", "term_similarity", "vector_similarity")
            if type(chunk.get(k)) in (float, int) and -1 <= chunk[k] <= 1
        }
        for code, body in re.findall(r"(?s)\b(R\d\d)\s+(.+?)(?=\s*R\d\d\s|$)", text):
            remember_clause(
                result,
                code,
                {
                    "text": code + " " + " ".join(body.split()),
                    "document": document,
                    "ref": f"{doc_id}/{chunk_id}#{code}",
                    "chunk_sha256": digest(text.encode()),
                    "scores": scores,
                },
            )
    return dict(sorted(result.items()))
