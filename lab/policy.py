"""Bind the reviewed purchasing rules to the fixed V1 optimization model.

The reference hashes belong to the solver release. They are never derived from
an incoming document or regenerated at startup. Ignore layout whitespace only.
"""

import re
from hashlib import sha256

V1 = {
    "R01": "a8d64ee602379e759122775a69e54c438339eae07df94e86bed6b52c2d666514",
    "R02": "755b8b76ef98f70ca3c21b9c410e78ea0c126e8f552310b5a8cdb4a489a7d0ae",
    "R03": "3ec75f2dfcbef19fe1bf2e8b6b5dc917d1b0599ab57eccb27977d01d1138332d",
    "R04": "a92737a5698aa06843b4f19c4e887656e97addd575a2c8a587e5edc7e7db30cc",
    "R05": "4595df8035453b2395b06e62b71fd390c1afa4401abcdadd24f4d610992c84c6",
}
CLAUSES = tuple(V1)


def fingerprint(text):
    return sha256("".join(text.split()).encode("utf-8")).hexdigest()


def assess(edition, rules, provider):
    """Check every retrieved clause, including its provenance, before solving."""
    missing = [code + " 制度原文" for code in CLAUSES if code not in rules]
    conflicts = []
    if edition != "V1":
        conflicts.append("当前核算器仅支持已复核的 V1 制度")
    for code in sorted(set(rules) - set(CLAUSES)):
        conflicts.append(code + " 未经核算器复核")
    for code, expected in V1.items():
        if code not in rules:
            continue
        row = rules[code]
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            conflicts.append(code + " 原文格式异常")
            continue
        ref = row.get("ref", "")
        if provider == "local":
            verified = ref == f"LAB-RULE-{edition}/{code}"
        else:
            verified = (
                provider == "ragflow"
                and row.get("document") == f"LAB-RULE-{edition}.md"
                and isinstance(ref, str)
                and re.fullmatch(r"[\w.-]+/[\w.-]+#" + code, ref)
            )
        if not verified:
            conflicts.append(code + " 来源无法核对")
        if row.get("conflict") or fingerprint(row["text"]) != expected:
            conflicts.append(code + " 条款与已复核的 V1 制度不一致")
    return missing, conflicts
