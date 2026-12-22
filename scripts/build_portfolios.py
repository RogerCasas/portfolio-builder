"""
build_portfolios.py — the five model portfolios from the local store (P5-M4).

PLAN
  1. Load the universe and weekly returns of every building-block fund (money, bond, equity).
  2. Build the model portfolio of each risk level (portfolio.build).
  3. Print a summary per level and save all five to data/store/portfolios.json (git-ignored,
     like the store: it is derived from CNMV data and changes with every refresh).

USAGE (CMD):  python scripts\\build_portfolios.py
              (after scripts\\build_store.py and scripts\\build_metrics.py)
"""

import json
from pathlib import Path

from portfolio_builder import portfolio as pf
from portfolio_builder.funddata import store

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "store" / "funds.sqlite"
OUT = ROOT / "data" / "store" / "portfolios.json"


# GOAL:   build, print and save the five portfolios.
# HOW:    one load of the inputs, then pf.build per level; the printout shows the block split,
#         expected vs target volatility, yearly cost and every holding with the reason it was
#         picked.
# RESULT: list of Portfolio dicts (also written to OUT).
def run(db: Path, out: Path) -> list[dict]:
    con = store.connect(db)
    universe, rets = pf.load_inputs(con)
    con.close()
    print(f"weekly returns: {len(rets)} weeks to {rets.index.max().date()}, {rets.shape[1]} funds")
    built = []
    for level in pf.LEVELS:
        p = pf.build(level, universe, rets)
        blocks = ", ".join(f"{k} {v:.0%}" for k, v in p.block_weights.items())
        print(f"\n--- level {level} {p.level_name}: {blocks}")
        print(
            f"    expected volatility {p.expected_vol:.1%} (target {p.target_vol:.1%}), "
            f"yearly cost {p.ter:.2f} %"
        )
        for h in p.holdings:
            print(f"    {h.weight:6.1%}  {h.block:<12}  {h.name[:50]:<50}  TER {h.ter:.2f}")
        built.append(p.to_dict())
    out.write_text(json.dumps(built, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nsaved {out}")
    return built


if __name__ == "__main__":
    run(DB, OUT)
