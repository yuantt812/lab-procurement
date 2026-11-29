"""One seed dataset, fixed parameterised queries, two database drivers."""

import csv
import os
import sqlite3
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = "doc_id kind sku room vendor qty locked_qty day_no end_day price_cents port_name edition".split()
NUMERIC = set("qty locked_qty day_no end_day price_cents".split())
CASES = {
    "LAB-001": {},
    "LAB-002": {"B-P": {"day_no": 6}},
    "LAB-003": {"REQ-01": {"price_cents": 1200000}},
    "LAB-004": {"REQ-01": {"edition": "V2"}},
    "LAB-005": {},
}
DDL = (
    "CREATE TABLE IF NOT EXISTS ledger (case_id VARCHAR(12) NOT NULL, "
    + ", ".join(
        f"{col} {'INTEGER' if col in NUMERIC else 'VARCHAR(40)'} NOT NULL" for col in COLUMNS
    )
    + ", PRIMARY KEY (case_id,doc_id))"
)


def seed_rows():
    for case, changes in CASES.items():
        filename = "joint-exam.csv" if case == "LAB-005" else "ledger.csv"
        with (ROOT / "data" / filename).open(encoding="utf8", newline="") as source:
            for row in csv.DictReader(source):
                item = {**row, **changes.get(row["doc_id"], {})}
                yield [case] + [int(item[c]) if c in NUMERIC else item[c] for c in COLUMNS]


def mysql_conn(admin=False):
    prefix = "MYSQL_ADMIN_" if admin else "MYSQL_"
    return pymysql.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv(prefix + "USER", "root" if admin else "lab_reader"),
        password=os.getenv(prefix + "PASSWORD", ""),
        database=os.getenv("MYSQL_DATABASE", "procurement_lab"),
        charset="utf8mb4",
        connect_timeout=5,
        read_timeout=12,
        cursorclass=pymysql.cursors.DictCursor,
    )


def init_db(data_dir, mysql=False):
    db = mysql_conn(admin=True) if mysql else sqlite3.connect(data_dir / "ledger.sqlite")
    prefix = "INSERT IGNORE" if mysql else "INSERT OR IGNORE"
    params = ",".join(["%s" if mysql else "?"] * (1 + len(COLUMNS)))
    try:
        cur = db.cursor()
        cur.execute(DDL)
        cur.executemany(
            f"{prefix} INTO ledger (case_id,{','.join(COLUMNS)}) VALUES ({params})",
            list(seed_rows()),
        )
        db.commit()
    finally:
        db.close()


def fetch(data_dir, case, stock_only):
    mysql = os.getenv("DB_PROVIDER", "portable") == "mysql"
    if mysql:
        db = mysql_conn()
    else:
        db = sqlite3.connect((data_dir / "ledger.sqlite").as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
    marker = "%s" if mysql else "?"
    sql = f"SELECT {','.join(COLUMNS)} FROM ledger WHERE case_id={marker}"
    if stock_only:
        sql += " AND kind IN ('stock','transit') AND sku IN ('P2425H','E2425H')"
    try:
        cur = db.cursor()
        cur.execute(sql + " ORDER BY doc_id LIMIT 201", (case,))
        rows = [dict(row) for row in cur.fetchall()]
        if len(rows) > 200:
            raise ValueError("超过台账预览上限，请缩小申请单范围")
        return rows
    finally:
        db.close()
