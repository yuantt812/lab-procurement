import json
import os
from datetime import datetime, timezone

from . import policy
from .operations import canonical
from .runtime import CURRENT, digest, note_files
from .solver import solve
from .sources import MODELS, ledger_from_file, target_models


def money(cents):
    return f"{cents / 100:,.2f}"


def inventory(rows):
    lines = []
    for sku in MODELS:
        stock = [r for r in rows if r["sku"] == sku and r["kind"] == "stock"]
        transit = [r for r in rows if r["sku"] == sku and r["kind"] == "transit" and r["qty"]]
        if not stock:
            lines.append(f"{sku} 待核验，缺少在库台账。")
            continue
        qty = sum(r["qty"] for r in stock)
        lock = sum(r["locked_qty"] for r in stock)
        days = (
            "、".join(
                (
                    f"{r['doc_id']} 余量交期待确认"
                    if r["locked_qty"] == r["qty"]
                    else "D+" + str(r["day_no"])
                )
                for r in transit
            )
            or "无在途批次"
        )
        ref = "、".join(r["doc_id"] for r in stock + transit)
        lines.append(
            f"{sku}：账面 {qty} 台，锁定 {lock} 台，可调拨 {qty - lock} 台，在途 {sum(r['qty'] for r in transit)} 台（{days}）。依据 {ref}。"
        )
    return lines


def check_rows(rows):
    missing = []
    stock_skus = {r["sku"] for r in rows if r["kind"] == "stock"}
    missing.extend("在库台账 " + sku for sku in sorted(set(MODELS) - stock_skus))
    for kind in ("request", "room", "crew", "offer", "stock", "freight"):
        if not any(r["kind"] == kind for r in rows):
            missing.append("台账类型 " + kind)
    for r in rows:
        if (
            r["qty"] < 0
            or not 0 <= r["locked_qty"] <= r["qty"]
            or r["price_cents"] < 0
            or r["day_no"] < 0
        ):
            missing.append("单据数值 " + r["doc_id"])
        if r["kind"] == "room" and not any(
            s["kind"] == "crew" and s["room"] == r["room"] for s in rows
        ):
            missing.append("班次 " + r["room"])
        if r["kind"] == "offer" and not any(
            s["kind"] == "freight" and s["vendor"] == r["vendor"] for s in rows
        ):
            missing.append("运费 " + r["vendor"])
    return missing


def finish():
    run = CURRENT.get()
    have = run.skills
    has_receipt = any(e["kind"] == "receipt" for e in run.case_snapshot.get("history", []))
    replay_note = (
        "按原班次回算的计划结果。已安装或已下单的数量与费用尚未登记，不能作为签收日后的补单指令。"
    )
    rows = ledger_from_file() if "ledger" in have else []
    specs = {
        sku: json.loads(run.file("read", "work", sku + ".json")) for sku in have.get("web", {})
    }
    rules = json.loads(run.file("read", "work", "rules.json")) if "rules" in have else {}
    public = [
        f"{p['sku']} 原生视频输入为 {'、'.join(p['ports'])}。{p['url']}" for p in specs.values()
    ]
    cached = [p["cached_at"] for p in specs.values() if p.get("cached_at")]
    if cached:
        captured = datetime.fromtimestamp(min(cached), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        public.append(f"本次复用 Tavily 于 {captured} 取得的厂家规格，未重新请求网页。")
    elif have.get("_tavily_delay") and len(specs) < len(MODELS):
        public.append(f"Tavily 限流，服务建议等待 {have['_tavily_delay']} 秒后重试。")
    if run.intent == "stock" and "baseline" in run.errors:
        return "待核验。" + run.errors["baseline"]
    if run.intent in ("web", "stock"):
        lines = public if run.intent == "web" else (inventory(rows) if rows else [])
        missing = (
            [m for m in target_models(run) if m not in specs]
            if run.intent == "web"
            else ([] if rows else ["库存单据"])
        )
        if run.intent == "stock" and rows:
            lines.append(f"台账版本：{run.case} · R{run.case_snapshot.get('revision', 0)}。")
        return "\n".join(lines + (["待核验：" + "、".join(missing)] if missing else []))
    edition = next((r["edition"] for r in rows if r["kind"] == "request"), "")
    provider = os.getenv("RULE_PROVIDER", "local")
    absent, conflicts = policy.assess(edition, rules, provider)
    conflicts = sorted(set(conflicts).union(have.get("_policy_conflicts", ())))
    missing = check_rows(rows) + [m + " 厂家接口" for m in MODELS if m not in specs] + absent
    checked = {
        "edition": edition,
        "provider": provider,
        "solver_policy": "V1",
        "accepted": not (absent or conflicts),
        "missing": absent,
        "conflicts": conflicts,
        "clauses": {
            k: {"ref": v["ref"], "sha256": policy.fingerprint(v["text"])}
            for k, v in rules.items()
            if isinstance(v, dict) and isinstance(v.get("text"), str) and v.get("ref")
        },
    }
    run.file(
        "write",
        "work",
        "policy-check.json",
        json.dumps(checked, ensure_ascii=False, indent=2).encode(),
    )
    notes = []
    for path in sorted(note_files(run.root / "input").values()):
        notes.append(run.file("read", "input", path.name).decode("utf8"))
    lines = [f"# {run.case} 教学机房采购核验", "", "## 核验结论", ""]
    if "baseline" in run.errors:
        answer = "待核验。" + run.errors["baseline"]
        lines.append(answer)
    elif missing or conflicts:
        answer = "待核验。"
        if missing:
            answer += "缺少 " + "、".join(missing) + "。"
        if conflicts:
            answer += "、".join(conflicts) + "。请复核制度后再核算。"
        lines += [answer, "", "## 已取得的证据", ""] + (inventory(rows) if rows else []) + public
        if rows:
            lines += [
                "报价与工期单据："
                + "、".join(r["doc_id"] for r in rows if r["kind"] in ("offer", "crew", "freight"))
                + "。"
            ]
    else:
        result = solve(rows, specs)
        result.update(
            case_revision=run.case_snapshot.get("revision", 0),
            case_sha256=digest(canonical(rows)),
            policy=checked,
        )
        if result["total"] > result["budget"]:
            result["funded_plan"] = solve(rows, specs, budget_limit=result["budget"])
        run.file(
            "write",
            "work",
            "allocation.json",
            json.dumps(result, ensure_ascii=False, indent=2).encode(),
        )
        label = "余额" if result["balance"] >= 0 else "超支"
        qualifier = "已能安装部分的支出" if result["served"] < result["demand"] else "最低支出"
        answer = f"{result['decision']}。可安装 {result['served']}/{result['demand']} 个工位，{qualifier} {money(result['total'])} 元，预算 {money(result['budget'])} 元，{label} {money(abs(result['balance']))} 元。"
        lines += [
            answer,
            "",
            "## 供应商分单",
            "",
            "| 供应商 | 物资或服务 | 工位所在机房 | 数量 | 单价（元） | 金额（元） | 单据 |",
            "|---|---|---|---:|---:|---:|---|",
        ]
        for vendor, items in sorted(result["payments"].items()):
            for it in items:
                lines.append(
                    f"| {vendor} | {it['item']} | {it['room'] or '整单'} | {it['qty']} | {money(it['unit'])} | {money(it['qty'] * it['unit'])} | {it['doc']} |"
                )
            lines.append(
                f"| **{vendor}小计** | | | | | **{money(result['subtotals'][vendor])}** | |"
            )
        if result.get("quotas"):
            lines += ["", "## 跨型号供货配额", ""]
            for quota in result["quotas"]:
                lines.append(
                    f"- {quota['vendor']}：显示器合计使用 {quota['used']}/{quota['limit']} 台，依据 {quota['doc']}。"
                )
        if funded := result.get("funded_plan"):
            lines += [
                "",
                "## 预算封顶后的工位与支出",
                "",
                f"预算上限 {money(funded['budget'])} 元，按原班次可覆盖 {funded['served']}/{funded['demand']} 个工位，支出 {money(funded['total'])} 元，结余 {money(funded['balance'])} 元。",
            ]
            for batch in funded["batches"]:
                lines.append(
                    f"- {batch['room']} 机房：可装 {batch['seats']} 位，缺 {batch['need'] - batch['seats']} 位。"
                )
        lines += ["", "## 批次交付", ""]
        for b in result["batches"]:
            lines.append(f"### {b['room']} 机房　{b['seats']}/{b['need']} 位")
            ready = "无" if b["arrival"] is None else f"D+{b['arrival']}"
            lines += [
                f"已分配物料到齐 {ready}，预约安装 D+{b['install']}，验收期限 D+{b['deadline']}，缺 {b['need'] - b['seats']} 位。",
                "",
            ]
            lines.extend(
                f"- {x['doc']}　{x['sku']} × {x['qty']}，D+{x['day']} 可用。" for x in b["picked"]
            )
            if b["need"] > b["seats"]:
                crew = next(r for r in rows if r["kind"] == "crew" and r["room"] == b["room"])
                if crew["qty"] < b["need"]:
                    lines.append(
                        f"预约单 {crew['doc_id']} 的安装容量为 {crew['qty']} 位，该房需求 {b['need']} 位。"
                    )
                port = next(
                    r["port_name"] for r in rows if r["kind"] == "room" and r["room"] == b["room"]
                )
                late = [
                    r
                    for r in rows
                    if r["kind"] in ("offer", "transit", "stock")
                    and r["qty"] > r["locked_qty"]
                    and port in specs.get(r["sku"], {}).get("ports", [])
                    and r["day_no"] > b["install"]
                ]
                if late:
                    lines.append(
                        "班次之后到货的兼容显示器："
                        + "、".join(f"{r['doc_id']}（D+{r['day_no']}）" for r in late)
                        + "。"
                    )
            lines.append("")
        lines += ["## 型号依据", ""] + public
    if has_receipt:
        lines.insert(lines.index(answer) + 1, "\n" + replay_note)
        answer += " " + replay_note
    heading = "## 适用制度" if checked["accepted"] else "## 制度检索记录（未经核准）"
    lines += ["", heading, ""] + [
        f"- {r['ref']}　{r['text']}"
        for r in rules.values()
        if isinstance(r, dict) and r.get("ref") and r.get("text")
    ]
    revision = run.case_snapshot.get("revision", 0)
    lines += ["", "## 台账版本与履约记录", "", f"会话案例 {run.case} · R{revision}。"]
    if rows:
        lines += [f"本次核算台账 SHA-256：{digest(canonical(rows))}。"]
    for change in run.case_snapshot.get("history", []):
        note = " ".join(change["note"].splitlines())
        lines.append(
            f"- R{change['revision']} · {change['doc_id']} · {change['before']} → {change['after']}。"
            + (f" 登记备注：{note}" if note else "")
        )
    if notes:
        lines += ["", "## 随单现场备注", ""] + notes
    name = run.case + "-采购核验.md"
    run.file("write", "output", name, ("\n".join(lines) + "\n").encode())
    return answer + " 已生成 " + name + "。"
