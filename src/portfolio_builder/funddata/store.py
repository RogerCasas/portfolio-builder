"""
SQLite fund store (P5-M2).

PLAN
  1. One file, data/store/funds.sqlite, built locally from the CNMV zips (never committed:
     CNMV legal notice allows only faithful reproduction, so we ship the code, not the data).
  2. Tables follow the CNMV hierarchy: funds → subfunds → share_classes, plus
     nav (one row per class per weekday), class_month (month-end AuM/unitholders) and
     class_facts (semiannual: fees, TER, returns, volatility). Later steps (returns, risk
     class, selection) read from here with plain SQL / pandas.
  3. Loading is idempotent: INSERT OR REPLACE on natural keys, so re-running the build after a
     new month arrives just adds/updates rows.
"""

import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS funds (
    fund_id TEXT PRIMARY KEY,          -- 'FI-9' = Tipo + CNMV register number
    name TEXT, etf INTEGER, manager TEXT, manager_group TEXT, depositary TEXT,
    last_seen TEXT                     -- last YYYYMM the fund appeared in FONDREGISTRO (alive)
);
CREATE TABLE IF NOT EXISTS subfunds (
    subfund_id TEXT PRIMARY KEY,       -- 'FI-9-0'
    fund_id TEXT, compartment INTEGER, name TEXT,
    category TEXT,                     -- CNMV VocacionInversora (latest semiannual file)
    fund_type TEXT,                    -- CNMV ClaseFondo (index tracker, fund of funds...)
    category_period TEXT
);
CREATE TABLE IF NOT EXISTS share_classes (
    isin TEXT PRIMARY KEY,
    subfund_id TEXT, class_no INTEGER, class_name TEXT, currency TEXT, last_seen TEXT
);
CREATE TABLE IF NOT EXISTS nav (
    isin TEXT, date TEXT, nav REAL,
    PRIMARY KEY (isin, date)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS class_month (
    isin TEXT, period TEXT, aum REAL, holders INTEGER,
    PRIMARY KEY (isin, period)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS class_facts (
    isin TEXT, period TEXT,
    aum REAL, holders REAL,
    -- fees accrued in the semester (June/December files)
    mgmt_fee_period REAL, mgmt_fee_base TEXT, depositary_fee_period REAL,
    entry_fee_max REAL, exit_fee_max REAL,
    ter_12m REAL,                      -- total expense ratio, sum of the last 4 quarters (%/year)
    ter_q0 REAL, ter_q1 REAL, ter_q2 REAL, ter_q3 REAL,  -- per quarter, not annualised
    ret_q0 REAL, ret_q1 REAL, ret_q2 REAL, ret_q3 REAL,
    vol_q0 REAL, vol_q1 REAL, vol_q2 REAL, vol_q3 REAL,
    PRIMARY KEY (isin, period)
);
CREATE TABLE IF NOT EXISTS loaded_files (name TEXT PRIMARY KEY, period TEXT, loaded_at TEXT);
"""


SCHEMA_VERSION = 2  # 2: TER per quarter + ter_12m, fees named *_period (2026-12-16)


# GOAL:   open the store, creating it if needed, and refuse an outdated one.
# HOW:    PRAGMA user_version holds the schema version; a store built by older code must be
#         rebuilt (build_store.py --rebuild) rather than silently mixing column meanings.
# RESULT: a connection with all tables present.
def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    version = con.execute("PRAGMA user_version").fetchone()[0]
    has_tables = con.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0
    if has_tables and version != SCHEMA_VERSION:
        con.close()
        raise RuntimeError(
            f"{path} was built with schema v{version}, code expects v{SCHEMA_VERSION}: "
            "run  python scripts/build_store.py --rebuild"
        )
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return con


# GOAL:   keep identity tables current. HOW: upsert; last_seen = file period (latest wins).
# RESULT: funds / subfunds / share_classes rows for every fund alive in that month.
def load_registro(con: sqlite3.Connection, period: str, funds: list[dict[str, Any]]) -> None:
    for f in funds:
        con.execute(
            "INSERT INTO funds VALUES (?,?,?,?,?,?,?) ON CONFLICT(fund_id) DO UPDATE SET "
            "name=excluded.name, etf=excluded.etf, manager=excluded.manager, "
            "manager_group=excluded.manager_group, depositary=excluded.depositary, "
            "last_seen=max(last_seen, excluded.last_seen)",
            (
                f["fund_id"],
                f["name"],
                int(f["etf"]),
                f["manager"],
                f["manager_group"],
                f["depositary"],
                period,
            ),
        )
        for s in f["subfunds"]:
            sid = f"{f['fund_id']}-{s['compartment']}"
            con.execute(
                "INSERT INTO subfunds (subfund_id, fund_id, compartment, name) VALUES (?,?,?,?) "
                "ON CONFLICT(subfund_id) DO UPDATE SET name=excluded.name",
                (sid, f["fund_id"], s["compartment"], s["name"]),
            )
            for k in s["classes"]:
                if not k["isin"]:
                    continue
                con.execute(
                    "INSERT INTO share_classes (isin, subfund_id, class_no, class_name, last_seen) "
                    "VALUES (?,?,?,?,?) ON CONFLICT(isin) DO UPDATE SET "
                    "subfund_id=excluded.subfund_id, class_no=excluded.class_no, "
                    "class_name=excluded.class_name, last_seen=max(last_seen, excluded.last_seen)",
                    (k["isin"], sid, k["class_no"], k["class_name"], period),
                )


# GOAL:   daily prices, weekdays only. HOW: skip Saturday/Sunday rows (some funds publish
#         weekend NAVs, others repeat Friday's; mixing them would create fake zero or tiny returns).
# RESULT: nav rows + one class_month row per class. Returns the number of NAV rows written.
def load_mens(con: sqlite3.Connection, period: str, rows) -> int:
    n = 0
    for r in rows:
        if not r["isin"]:
            continue
        weekday_navs = [(r["isin"], d.isoformat(), v) for d, v in r["navs"] if d.weekday() < 5]
        con.executemany("INSERT OR REPLACE INTO nav VALUES (?,?,?)", weekday_navs)
        n += len(weekday_navs)
        con.execute(
            "INSERT OR REPLACE INTO class_month VALUES (?,?,?,?)",
            (r["isin"], period, r["aum"], r["holders"]),
        )
    return n


# GOAL:   category on the sub-fund, fees/TER/returns/volatility on the class.
# HOW:    category only overwritten by a newer (or equal) period, so loading order can't regress it.
# RESULT: subfunds.category filled; class_facts row per class and period.
def load_trim(con: sqlite3.Connection, period: str, rows: list[dict[str, Any]]) -> None:
    cols = [
        "aum",
        "holders",
        "mgmt_fee_period",
        "mgmt_fee_base",
        "depositary_fee_period",
        "entry_fee_max",
        "exit_fee_max",
        "ter_12m",
    ] + [f"{k}_q{i}" for k in ("ter", "ret", "vol") for i in range(4)]
    for r in rows:
        sid = f"{r['fund_id']}-{r['compartment']}"
        con.execute(
            "INSERT INTO subfunds (subfund_id, fund_id, compartment, category, fund_type, "
            "category_period) VALUES (?,?,?,?,?,?) ON CONFLICT(subfund_id) DO UPDATE SET "
            "category=excluded.category, fund_type=excluded.fund_type, "
            "category_period=excluded.category_period "
            "WHERE subfunds.category_period IS NULL "
            "OR excluded.category_period >= subfunds.category_period",
            (sid, r["fund_id"], r["compartment"], r["category"], r["fund_type"], period),
        )
        if not r["isin"]:
            continue
        con.execute("UPDATE share_classes SET currency=? WHERE isin=?", (r["currency"], r["isin"]))
        con.execute(
            f"INSERT OR REPLACE INTO class_facts (isin, period, {', '.join(cols)}) "
            f"VALUES (?,?,{','.join('?' * len(cols))})",
            (r["isin"], period, *[r[c] for c in cols]),
        )
