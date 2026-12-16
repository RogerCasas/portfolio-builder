"""
fetch_cnmv.py — download the CNMV individual fund files (P5-M2).

PLAN
  For each year in [--from-year, current year]: read the year page, download every monthly zip
  not downloaded before, save it as data/raw/cnmv/YYYYMM.zip, wait a second between downloads
  (be polite to a public server). data/raw/ is git-ignored: the data stays on your machine.

USAGE (CMD, inside the repo with the venv active):
    python scripts\\fetch_cnmv.py                  (2020 → now; ~85 zips, a few hundred MB)
    python scripts\\fetch_cnmv.py --from-year 2024
    python scripts\\fetch_cnmv.py --refresh        (re-download the current year's files)
"""

import argparse
import datetime as dt
import json
import time
import urllib.request
from pathlib import Path

from portfolio_builder.funddata.cnmv_site import USER_AGENT, YEAR_PAGE, parse_links, zip_period

RAW = Path(__file__).resolve().parents[1] / "data" / "raw" / "cnmv"
INDEX = RAW / "_index.json"


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-year", type=int, default=2020)
    ap.add_argument("--refresh", action="store_true", help="re-download this year's files")
    args = ap.parse_args()

    RAW.mkdir(parents=True, exist_ok=True)
    index = json.loads(INDEX.read_text()) if INDEX.exists() else {}
    this_year = dt.date.today().year
    new = skipped = failed = 0

    # GOAL: walk the years, oldest first. HOW: one page per year, one zip per link.
    # RESULT: data/raw/cnmv/YYYYMM.zip for every published month; index updated as we go.
    for year in range(args.from_year, this_year + 1):
        try:
            urls = parse_links(get(YEAR_PAGE.format(year=year)).decode("utf-8", "replace"))
        except Exception as e:  # network or page change: report and keep going
            print(f"{year}: page failed ({e})")
            failed += 1
            continue
        print(f"{year}: {len(urls)} files listed")
        for url in urls:
            known = index.get(url)
            if known and (RAW / f"{known}.zip").exists():
                if not (args.refresh and known.startswith(str(this_year))):
                    skipped += 1
                    continue
            try:
                payload = get(url)
            except Exception as e:
                print(f"   download failed ({e}): {url}")
                failed += 1
                continue
            period = zip_period(payload)
            if period is None:
                print(f"   not a CNMV zip, skipped: {url}")
                failed += 1
                continue
            (RAW / f"{period}.zip").write_bytes(payload)
            index[url] = period
            INDEX.write_text(json.dumps(index, indent=1, sort_keys=True))
            new += 1
            print(f"   {period}.zip  {len(payload) / 1e6:.1f} MB")
            time.sleep(1)

    print(f"\nDone: {new} downloaded, {skipped} already there, {failed} failed → {RAW}")


if __name__ == "__main__":
    main()
