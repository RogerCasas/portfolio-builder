"""
build_metrics.py — metrics, asset classes, investable universe and KID check (P5-M2 slice 2).

PLAN
  1. compute_metrics(): returns, volatility, max drawdown, PRIIPs MRM class per share class.
  2. select_universe(): the funds a model portfolio may hold (one class per sub-fund).
  3. validate_against_kids(): our MRM vs the SRI printed in real KIDs (data/kid_sri_check.csv).
  4. Save class_metrics and universe tables in the store; print a summary.

USAGE (CMD):  python scripts\\build_metrics.py
"""

from pathlib import Path

import pandas as pd

from portfolio_builder.funddata import store
from portfolio_builder.funddata.universe import (
    compute_metrics,
    select_universe,
    validate_against_kids,
)

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "store" / "funds.sqlite"
KIDS = ROOT / "data" / "kid_sri_check.csv"


def run(db: Path, kids_csv: Path) -> dict:
    con = store.connect(db)
    metrics = compute_metrics(con)
    universe, steps = select_universe(metrics)
    cols = [c for c in metrics.columns if c != "suspect"] + ["suspect"]
    metrics[cols].to_sql("class_metrics", con, if_exists="replace", index_label="isin")
    universe.to_sql("universe", con, if_exists="replace", index_label="isin")
    kids, stats = validate_against_kids(con, pd.read_csv(kids_csv))
    con.close()

    print(f"--- metrics (5-year window to {metrics.attrs['end']})")
    print(f"classes with ≥ 2 years of prices: {len(metrics)}")
    print("asset class source:", metrics["class_source"].value_counts().to_dict())
    print("\n--- universe filters (classes removed)")
    for k, v in steps.items():
        print(f"   {v:5}  {k}")
    print("\n--- universe by asset class (sub-funds, median TER %, median vol %, MRM spread)")
    g = universe.groupby("asset_class")
    summary = pd.DataFrame(
        {
            "funds": g.size(),
            "ter_med": g["ter"].median().round(2),
            "vol_med": (g["vol_ann"].median() * 100).round(1),
            "mrm_min": g["mrm"].min(),
            "mrm_max": g["mrm"].max(),
        }
    ).sort_values("funds", ascending=False)
    print(summary.to_string())
    print(f"\n--- our MRM vs KID SRI ({stats['n']} funds)")
    if stats["n"]:
        print(kids.to_string(index=False))
        print(
            f"risk class  exact: {stats['exact']:.0%}   within one class: {stats['within_1']:.0%}"
        )
        print(
            f"yearly cost ({stats['cost_n']} funds): median gap "
            f"{stats['cost_median_gap']:.2f} pp, within 0.1 pp: {stats['cost_within_0_1']:.0%}"
        )
    return {"steps": steps, "kid_stats": stats, "universe": len(universe)}


if __name__ == "__main__":
    run(DB, KIDS)
