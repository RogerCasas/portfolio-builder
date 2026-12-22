"""
A small synthetic fund market (P5-M4 tests → M5 eval and demo).

PLAN
  21 made-up funds driven by one equity factor and one bond factor, with the quirks the picking
  rules must handle: a near duplicate, two funds of the same group, an entry fee, a sector fund
  that does not follow the market, a "bond" fund too calm to be one, and a mixed fund that is not
  a building block. Used by the tests, by the explanation eval in CI (no CNMV download needed)
  and by the API when PB_DEMO_MARKET=1 (fund names start with "DEMO FUND", so nobody mistakes
  them for real funds).
"""

import numpy as np
import pandas as pd

from portfolio_builder.funddata import categories as cat


def demo_market(seed: int = 7) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Universe + weekly returns: 10 equity, 7 bond, 4 money funds with known quirks."""
    rng = np.random.default_rng(seed)
    n = 156
    eq_factor = rng.normal(0.0015, 0.02, n)
    bond_factor = rng.normal(0.0003, 0.004, n)
    rows, rets = [], {}

    def add(isin, block, group, ter, series, entry=0.0):
        rets[isin] = series
        rows.append(
            dict(
                isin=isin,
                asset_class=block,
                manager_group=group,
                manager=group + " SGIIC",
                policy_name=f"DEMO FUND {isin}",
                ter=ter,
                aum=100e6,
                entry_fee_max=entry,
                exit_fee_max=0.0,
                vol_ann=float(np.std(series) * np.sqrt(52)),
            )
        )

    base = eq_factor + rng.normal(0, 0.004, n)
    add("E01", cat.EQUITY, "G1", 0.10, base)
    add("E02", cat.EQUITY, "G2", 0.12, base + rng.normal(0, 0.0005, n))  # near duplicate of E01
    add("E03", cat.EQUITY, "G1", 0.15, eq_factor + rng.normal(0, 0.006, n))  # same group as E01
    add("E04", cat.EQUITY, "G3", 0.05, eq_factor + rng.normal(0, 0.006, n), entry=2.0)  # fee
    add("E05", cat.EQUITY, "G4", 0.08, 0.3 * eq_factor + rng.normal(0, 0.03, n))  # sector fund
    for i, g in enumerate(["G5", "G6", "G7", "G8", "G9"], start=6):
        add(f"E{i:02}", cat.EQUITY, g, 0.20 + i / 100, eq_factor + rng.normal(0, 0.007, n))
    add("B01", cat.BOND, "G1", 0.10, bond_factor + rng.normal(0, 0.001, n))
    add("B02", cat.BOND, "G2", 0.11, rng.normal(0.0001, 0.0005, n))  # too calm for a bond fund
    for i, g in enumerate(["G3", "G4", "G5", "G6", "G7"], start=3):
        add(f"B{i:02}", cat.BOND, g, 0.15 + i / 100, bond_factor + rng.normal(0, 0.002, n))
    for i, g in enumerate(["G8", "G9", "G10", "G11"], start=1):
        add(f"M{i:02}", cat.MONEY, g, 0.10 + i / 100, rng.normal(0.0006, 0.0003, n))
    add("X01", cat.MIXED_EQUITY, "G12", 0.01, 0.6 * eq_factor)  # never used: not a building block
    weeks = pd.date_range("2023-09-01", periods=n, freq="W-FRI")
    return pd.DataFrame(rows).set_index("isin"), pd.DataFrame(rets, index=weeks)
