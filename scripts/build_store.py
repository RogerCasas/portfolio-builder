"""
build_store.py — turn the downloaded CNMV zips into the SQLite fund store (P5-M2).

PLAN
  1. Take every data/raw/cnmv/YYYYMM.zip in date order (oldest first, so newer data wins).
  2. For each zip: FONDREGISTRO → identity tables, FONDMENS → weekday NAVs + month-end AuM,
     FONDTRIM (June/December zips) → category, fees, TER, returns, volatility.
  3. Skip zips already loaded (loaded_files table) unless --rebuild.
  4. Print a summary: funds, classes, NAV rows, date range, categories.

USAGE (CMD):  python scripts\\build_store.py   [--rebuild]
"""

import argparse
import datetime as dt
import zipfile
from pathlib import Path

from portfolio_builder.funddata import cnmv_xml, store

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "cnmv"
DB = ROOT / "data" / "store" / "funds.sqlite"


def member(z: zipfile.ZipFile, prefix: str) -> bytes | None:
    for n in z.namelist():
        if n.upper().startswith(prefix + "_") and n.lower().endswith(".xml"):
            return z.read(n)
    return None


# GOAL:   load one month. HOW: parse each XML that is present and hand it to the store.
# RESULT: rows committed in one transaction (a crash never leaves half a month).
def load_zip(con, path: Path) -> str:
    z = zipfile.ZipFile(path)
    parts = []
    with con:
        if (x := member(z, "FONDREGISTRO")) is not None:
            period, funds = cnmv_xml.parse_registro(x)
            store.load_registro(con, period, funds)
            parts.append(f"registry {len(funds)}")
        if (x := member(z, "FONDMENS")) is not None:
            period, rows = cnmv_xml.parse_mens(x)
            parts.append(f"nav rows {store.load_mens(con, period, rows)}")
        if (x := member(z, "FONDTRIM")) is not None:
            period, rows = cnmv_xml.parse_trim(x)
            store.load_trim(con, period, rows)
            parts.append(f"facts {len(rows)}")
        con.execute(
            "INSERT OR REPLACE INTO loaded_files VALUES (?,?,?)",
            (path.name, path.stem, dt.datetime.now().isoformat(timespec="seconds")),
        )
    return ", ".join(parts)


def build(raw: Path, db: Path, rebuild: bool = False) -> None:
    if rebuild and db.exists():
        db.unlink()
    con = store.connect(db)
    done = {r[0] for r in con.execute("SELECT name FROM loaded_files")}
    for path in sorted(raw.glob("[0-9]" * 6 + ".zip")):
        if path.name in done:
            continue
        print(f"{path.name}: {load_zip(con, path)}")
    summary(con)
    con.close()


def summary(con) -> None:
    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731
    print("\n--- fund store")
    print(
        "funds:",
        q("SELECT count(*) FROM funds")[0][0],
        "| alive at last month:",
        q("SELECT count(*) FROM funds WHERE last_seen=(SELECT max(last_seen) FROM funds)")[0][0],
    )
    print(
        "sub-funds:",
        q("SELECT count(*) FROM subfunds")[0][0],
        "| share classes:",
        q("SELECT count(*) FROM share_classes")[0][0],
    )
    print(
        "nav rows:",
        q("SELECT count(*) FROM nav")[0][0],
        "| dates:",
        q("SELECT min(date), max(date) FROM nav")[0],
    )
    print("categories (sub-funds):")
    for cat, n in q(
        "SELECT coalesce(category,'(none)'), count(*) FROM subfunds GROUP BY 1 ORDER BY 2 DESC"
    ):
        print(f"   {n:5}  {cat}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    build(RAW, DB, a.rebuild)
