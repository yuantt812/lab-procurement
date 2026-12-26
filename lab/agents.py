"""DeepAgents delegates with its native task tool. A bounded policy emits legal actions."""

import json
import os
import uuid
from contextlib import contextmanager

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool

from . import policy, sources
from .delivery import finish
from .operations import BaselineMismatch
from .routing import scope_of
from .runtime import CURRENT, PARENT, call, digest

DESCRIPTIONS = {
    "ledger": "读取校内申请、库存、报价和预约班次。",
    "rules": "定位本次申请适用的制度版本和条款。",
    "web": "按完整型号检索制造商的原生视频输入。",
}
PROMPTS = {
    "ledger": "只查询本次申请；数据库只使用已注册的只读查询。把完整结果写入会话 CSV，只返回摘要。",
    "rules": "先列出绑定目标数据集的助手，再提取对应版本的制度原文。每条结论必须保留条款编号。",
    "web": "只采信货号与完整型号均匹配的厂家接口表。不得用近似型号、线材或配件描述推断显示器输入。",
}
ROUTES = {"web": ["web"], "stock": ["ledger"], "mixed": ["ledger", "rules", "web"], "other": []}


def choose(system, prompt, choices, field, demonstrations=()):
    run = CURRENT.get()
    deepseek = os.getenv("ROUTER_PROVIDER") == "deepseek"
    if deepseek:
        example = json.dumps({field: choices[0]}, ensure_ascii=False)
        system += (
            f"\n只输出一个 JSON 对象，格式示例 {example}。"
            f"{field} 的可选值为 {json.dumps(choices, ensure_ascii=False)}。"
        )
    schema = {
        "type": "object",
        "properties": {field: {"type": "string", "enum": choices}},
        "required": [field],
        "additionalProperties": False,
    }
    turns = [{"role": "system", "content": system}]
    for example, label in demonstrations:
        turns.extend(
            [
                {"role": "user", "content": example},
                {"role": "assistant", "content": json.dumps({field: label}, ensure_ascii=False)},
            ]
        )
    turns.append({"role": "user", "content": prompt})
    body = {
        "model": os.getenv("MODEL_NAME", "local-qwen"),
        "messages": turns,
        "temperature": 0,
        "max_tokens": 48,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "choice", "strict": True, "schema": schema},
        },
    }
    if deepseek:
        # The official service accepts JSON mode. The enum is validated locally
        # and its token is never forwarded to a user-selected local base URL.
        key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if not key:
            raise ValueError("缺少 DeepSeek 凭据")
        url = "https://api.deepseek.com/chat/completions"
        body.update(
            model="deepseek-flash",
            max_tokens=96,
            thinking={"type": "disabled"},
            response_format={"type": "json_object"},
        )
    else:
        url = (
            os.getenv("MODEL_BASE_URL", "http://127.0.0.1:18881/v1").rstrip("/")
            + "/chat/completions"
        )
        key = os.getenv("MODEL_API_KEY")
    headers = {"Authorization": "Bearer " + key} if key else {}
    data = sources.request_json(url, body, headers)
    if deepseek and data.get("model") not in (None, "deepseek-flash"):
        raise ValueError("DeepSeek 接口返回了非 Flash 模型")
    try:
        response = data["choices"][0]
        parsed = json.loads(response["message"]["content"])
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("模型未返回有效 JSON") from exc
    if (
        response.get("finish_reason") not in (None, "stop")
        or not isinstance(parsed, dict)
        or set(parsed) != {field}
        or parsed[field] not in choices
    ):
        raise ValueError("模型返回了未注册的动作")
    value = parsed[field]
    run.emit(
        "model_choice",
        field=field,
        value=value,
        model=data.get("model"),
        usage={k: v for k, v in data.get("usage", {}).items() if isinstance(v, int)},
    )
    return value


def detect_intent():
    run = CURRENT.get()
    q = run.question
    scope = scope_of(q)
    router = os.getenv("ROUTER_PROVIDER", "rules")
    if router == "rules":
        run.emit("route", intent=scope.intent, provider="rules")
        return scope.intent
    if router not in ("model", "deepseek"):
        raise ValueError("未注册的意图路由")
    system = "你负责判断用户要交付的最终成果。如果要报价、预算、安装、分单，选择综合采购。仅查现货或在途是库存台账，仅查公开型号参数是厂家规格。按示例选择一个类别。"
    examples = [
        ("只想知道显示器的原生 HDMI 输入", "web"),
        ("盘点仓库里的显示器和未到货数量", "stock"),
        ("要分配给两个机房并核对费用，出一份分单", "mixed"),
        ("如何做菜？", "other"),
    ]
    guess = choose(system, q, ["other", "stock", "mixed", "web"], "category", examples)
    intent = scope.intent if scope.explicit else guess
    run.emit("route", intent=intent, provider=router, proposed=guess, corrected=guess != intent)
    return intent


@contextmanager
def agent_parent(run):
    active = run.skills.get("_active", {})
    token = PARENT.set(active.get("id", "root"))
    try:
        yield
    finally:
        PARENT.reset(token)


def business(name, fn, **args):
    run = CURRENT.get()
    with agent_parent(run):
        try:
            with call("tool_start", name, args=args):
                result = fn(**args)
        except (KeyError, ValueError, OSError, RuntimeError, StopIteration) as exc:
            if isinstance(exc, BaselineMismatch):
                run.errors["baseline"] = str(exc)
            # Avoid returning provider headers or secrets. Full external failures remain visible as types.
            detail = str(exc)[:140] if isinstance(exc, ValueError) else type(exc).__name__
            return {"error": detail}
        return result


@tool
def query_ledger() -> dict:
    """按本次申请号运行已注册的台账查询并写入 CSV。"""
    item = business("query_ledger", sources.read_ledger)
    if "error" not in item:
        CURRENT.get().skills["ledger"] = item
    return item


@tool
def model_ports(sku: str) -> dict:
    """按完整型号核对厂家原生视频接口。"""

    def query(sku):
        evidence = sources.lookup(sku)
        if evidence["provider"] in ("snapshot", "exa"):
            CURRENT.get().emit(
                "source_result", source=evidence["provider"], operation="product", sku=sku
            )
        CURRENT.get().file(
            "write", "work", sku + ".json", json.dumps(evidence, ensure_ascii=False).encode()
        )
        return evidence

    item = business("model_ports", query, sku=sku)
    if "error" not in item:
        CURRENT.get().skills.setdefault("web", {})[sku] = item
    return item


def edition():
    run = CURRENT.get()
    if "ledger" not in run.skills:
        raise ValueError("缺少申请制度版本")
    return next(r["edition"] for r in sources.ledger_from_file() if r["kind"] == "request")


def source_binding(assistant):
    """Link the lookup and retrieval without disclosing the tenant configuration."""
    if "dataset" not in assistant:
        return {}
    return {
        "assistant_sha256": digest(assistant["id"].encode()),
        "dataset_sha256": digest(assistant["dataset"].encode()),
    }


@tool
def list_assistants() -> dict:
    """列出与本单制度版本相符的助手。"""
    run = CURRENT.get()

    def query():
        ver = edition()
        items = sources.assistants(ver)
        run.skills["_edition"] = ver
        if not items:
            raise ValueError(ver + " 无可用的已绑定助手")
        run.skills["_assistant"] = items[0]
        run.emit(
            "source_result",
            source=os.getenv("RULE_PROVIDER", "local"),
            operation="list_assistants",
            edition=ver,
            bound=True,
            **source_binding(items[0]),
        )
        return {"assistant": items[0]["id"], "edition": ver}

    return business("list_assistants", query)


@tool
def find_clauses() -> dict:
    """从已绑定的数据集检索条款编号、原文与引用。"""
    run = CURRENT.get()

    def query():
        rows = sources.retrieve(run.skills["_assistant"], run.skills["_edition"])
        raw = json.dumps(rows, ensure_ascii=False).encode()
        run.file("write", "work", "rules.json", raw)
        run.skills["rules"] = rows
        provider = os.getenv("RULE_PROVIDER", "local")
        missing, conflicts = policy.assess(run.skills["_edition"], rows, provider)
        # A conflicting clause is evidence worth retaining, even if a retry omits it.
        if conflicts:
            run.file("write", "work", f"rules-conflict-{run.attempts['rules']}.json", raw)
        seen = run.skills.setdefault("_policy_conflicts", set())
        seen.update(conflicts)
        conflicts = sorted(seen)
        run.emit(
            "source_result",
            source=provider,
            operation="retrieval",
            edition=run.skills["_edition"],
            clauses=sorted(rows),
            refs=[r["ref"] for r in rows.values()],
            missing=missing,
            conflicts=conflicts,
            **source_binding(run.skills["_assistant"]),
        )
        if missing or conflicts:
            raise ValueError("、".join(missing + conflicts))
        return rows

    return business("find_clauses", query)


@tool
def publish_result() -> str:
    """核对证据完整性、计算采购组合并生成页面结论或可下载报告。"""
    run = CURRENT.get()
    with call("tool_start", "publish_result"):
        run.final = finish()
    return run.final


TOOLS = {"ledger": [query_ledger], "rules": [list_assistants, find_clauses], "web": [model_ports]}


def message(name, args):
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": uuid.uuid4().hex, "type": "tool_call"}],
    )


def complete(run, role):
    if role == "web":
        return set(run.skills.get(role, {})) == set(sources.target_models(run))
    if role == "rules":
        return not run.skills.get("_policy_conflicts") and set(run.skills.get(role, {})) == set(
            sources.CLAUSES
        )
    return role in run.skills


class ProcurementPolicy(BaseChatModel):
    role: str = "main"

    @property
    def _llm_type(self):
        return "bounded-procurement-policy"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        run = CURRENT.get()
        reply = self.supervise(run) if self.role == "main" else self.specialist(run, messages)
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def supervise(self, run):
        if run.final:
            return AIMessage(content=run.final)
        if not run.intent:
            run.intent = detect_intent()
        active = run.skills.pop("_active", None)
        if active:
            role = active["name"]
            ok = complete(run, role)
            run.emit("call_end", name=role, call_id=active["id"], ok=ok)
            if not ok:
                run.emit("evidence_gap", source=role, attempt=run.attempts[role])
        if "baseline" in run.errors:
            return message("publish_result", {})
        for role in ROUTES[run.intent]:
            n = run.attempts.get(role, 0)
            if complete(run, role) or n >= 2:
                continue
            if role == "web" and run.skills.get("_tavily_delay", 0) > 65:
                # A long Retry-After cannot be satisfied within this interactive run.
                continue
            run.attempts[role] = n + 1
            cid = uuid.uuid4().hex[:12]
            run.skills["_active"] = {"name": role, "id": cid}
            run.emit("assistant_call", name=role, call_id=cid, attempt=n + 1)
            return message(
                "task",
                {"subagent_type": role, "description": DESCRIPTIONS[role] + " " + run.question},
            )
        if run.intent == "other":
            run.final = "请明确要查厂家规格、查库存，还是生成采购分单。本次未启动核验。"
        return AIMessage(content=run.final) if run.final else message("publish_result", {})

    def specialist(self, run, messages):
        role = self.role
        recent = [m for m in messages if isinstance(m, ToolMessage)]
        if complete(run, role) or (
            recent and ('"error"' in str(recent[-1].content) or recent[-1].status == "error")
        ):
            return AIMessage(content=str(recent[-1].content) if recent else "证据已归档")
        if role == "ledger":
            return message("query_ledger", {})
        if role == "rules":
            return message("find_clauses" if recent else "list_assistants", {})
        left = [sku for sku in sources.target_models(run) if sku not in run.skills.get("web", {})]
        first = left[0]
        if len(left) > 1 and os.getenv("ROUTER_PROVIDER") in ("model", "deepseek"):
            with agent_parent(run):
                first = choose(
                    PROMPTS[role], run.question + " 选择第一个要核对的完整型号。", left, "sku"
                )
        return message("model_ports", {"sku": first})


def execute(run):
    specs = [
        {
            "name": role,
            "description": desc,
            "system_prompt": PROMPTS[role],
            "model": ProcurementPolicy(role=role),
            "tools": TOOLS[role],
        }
        for role, desc in DESCRIPTIONS.items()
    ]
    backend = FilesystemBackend(root_dir=run.root / "work", virtual_mode=True)
    run.backend = backend
    graph = create_deep_agent(
        model=ProcurementPolicy(),
        tools=[publish_result],
        subagents=specs,
        backend=backend,
        system_prompt="核验有关教学机房的申请。单源问题按来源回答；混合任务收齐三源再汇总，缺证须明确指出。",
    )
    graph.invoke(
        {"messages": [("user", run.question)]},
        {"configurable": {"thread_id": run.thread_id}, "recursion_limit": 40},
    )
    if not run.final:
        raise RuntimeError("本次运行缺少终态")
    return run.final
