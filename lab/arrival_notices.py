"""Original teaching-case arrival notices and the fixed project calendar."""

import csv
from datetime import date

from . import ledger

PROJECT_START = date(2026, 11, 21)
BUSINESS_DATE = date(2026, 11, 29)
BUSINESS_DAY = (BUSINESS_DATE - PROJECT_START).days
# These cases amend one original purchase request and share its arrival notice.
BASELINE_VARIANTS = {"LAB-002", "LAB-003", "LAB-004"}


def project_metadata(case):
    if case not in ledger.CASES:
        raise KeyError(case)
    origin = "LAB-001" if case in BASELINE_VARIANTS else case
    with (ledger.ROOT / "data" / "arrival-notices.csv").open(encoding="utf8", newline="") as source:
        notices = {r["doc_id"]: r for r in csv.DictReader(source) if r["origin_case"] == origin}
    return {
        "case_id": case,
        "project_start": PROJECT_START.isoformat(),
        "business_date": BUSINESS_DATE.isoformat(),
        "business_day": BUSINESS_DAY,
        "calendar_mode": "teaching_fixed",
        "arrival_notices": notices,
    }
