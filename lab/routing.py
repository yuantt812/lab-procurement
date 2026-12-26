"""Separate requested work from exclusions before dispatching specialists."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Scope:
    intent: str
    explicit: bool


_ONLY = re.compile(r"(?:仅|只)(?:需要?|要|想)?(?:查询?|看|读|了解|知道|盘点|核对|核验|检索)|只要|仅需")
_NEGATION = re.compile(
    r"不需要?|不必|不用|无须|无需|不要|不想|避免|排除|(?<!分)别(?=查|看|算|生成)|"
    r"不(?=查|看|含|涉及|考虑|计算|核算|生成|做|出单|要)"
)
_CLAUSE = re.compile(rf"[，,。；;！!？?\n]|但是|而是|改为|还要|但|(?={_ONLY.pattern})")
_STOCK = re.compile(r"台账|库存|在途|锁定|现货|可调拨|账面量|未到货")
_WEB = re.compile(r"厂家|厂商|端口|视频输入|规格|接口|型号参数|原生输入|HDMI|DisplayPort|VGA", re.I)
_PURCHASE = re.compile(r"采购(?!台账|库存)|分单|预算|核验|安装安排|报价|核对费用|复算|重算")
_SUBJECT = r"预算|采购预算|分单|采购分?单|库存|在途|台账|厂家规格|报价"
_NEGATED_SUBJECT = re.compile(rf"(?:{_SUBJECT})(?:[和及与、](?:{_SUBJECT}))*(?:就|也|都|均)?")


def split_request(question):
    """Separate both '不用算预算' and '预算不用算', even next to '只查'."""
    question = re.sub(r"(?:不要|不是|不能)(?:只|仅)(?=查)", "", question)
    wanted, excluded = [], []
    for clause in _CLAUSE.split(question):
        negation = _NEGATION.search(clause)
        if not negation:
            wanted.append(clause)
            continue
        prefix = clause[:negation.start()].strip()
        if _NEGATED_SUBJECT.fullmatch(prefix):
            excluded.append(clause)
        else:
            wanted.append(prefix)
            excluded.append(clause[negation.start():])
    return " ".join(wanted), " ".join(excluded)


def scope_of(question):
    """Conflicting restrictions require clarification, never a larger purchase task."""
    text, excluded = split_request(question)
    only = bool(_ONLY.search(text))
    stock, web = bool(_STOCK.search(text)), bool(_WEB.search(text))
    # In “仅核验库存” the verb qualifies the single source, not a procurement.
    if stock or web:
        text = re.sub(r"(?:仅|只)(?:需要?|要|想)?核验", "", text)
    purchase = bool(_PURCHASE.search(text))
    if only and sum((stock, web, purchase)) > 1:
        return Scope("other", True)
    if purchase:
        # A purchase requires all three sources and includes the budget calculation.
        if any(pattern.search(excluded) for pattern in (_STOCK, _WEB, _PURCHASE)):
            return Scope("other", True)
        return Scope("mixed", only or bool(excluded) or bool(re.search("采购|预算|分单", text)))
    if stock and web and excluded:
        return Scope("other", True)
    intent = "stock" if stock else "web" if web else "other"
    return Scope(intent, only or bool(excluded))
