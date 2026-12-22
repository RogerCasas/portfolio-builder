"""
Tests for the risk model and the model portfolios (P5-M4), on synthetic data only.

GOAL:   prove the maths (Ledoit-Wolf, risk parity), the gap handling of weekly returns and the
        portfolio rules (bands, weights, picking rules, ESG note) without the CNMV store.
HOW:    a fixed matrix with scikit-learn's answer for Ledoit-Wolf; seeded random covariance
        matrices for risk parity; a tiny SQLite NAV table for gaps; a synthetic universe driven by
        an equity factor and a bond factor for the portfolio rules.
RESULT: pytest passes in CI with no data download.
"""

import sqlite3

import numpy as np
import pandas as pd
import pytest

from portfolio_builder import backtest as bt
from portfolio_builder import portfolio as pf
from portfolio_builder import riskmodel
from portfolio_builder.funddata import categories as cat

# ---------------------------------------------------------------- risk model


def test_ledoit_wolf_matches_scikit_learn():
    # Expected numbers computed once with sklearn.covariance.LedoitWolf (scikit-learn 1.10) on
    # this matrix; scikit-learn is not a dependency of the project.
    x = (
        np.array(
            [[(i * 7 + j * 3) % 11 - 5 + 0.5 * ((i * j) % 4) for j in range(4)] for i in range(12)],
            float,
        )
        / 100
    )
    cov, shrink = riskmodel.ledoit_wolf(x)
    assert shrink == pytest.approx(0.6889719631361506, abs=1e-12)
    assert cov[0, :2] == pytest.approx([9.92810228e-04, -1.83592938e-05], rel=1e-7)
    assert np.allclose(cov, cov.T)


def test_risk_parity_equal_contributions_random():
    rng = np.random.default_rng(42)
    for _ in range(50):
        p = int(rng.integers(2, 9))
        a = rng.normal(size=(p, p)) * rng.uniform(0.001, 0.05, size=p)
        cov = a @ a.T + np.eye(p) * 1e-6
        w = riskmodel.risk_parity(cov)
        assert w.sum() == pytest.approx(1.0)
        assert (w > 0).all()
        assert riskmodel.risk_contributions(w, cov) == pytest.approx(np.full(p, 1 / p), abs=1e-6)


def test_risk_parity_two_uncorrelated_assets_is_inverse_vol():
    cov = np.diag([0.02**2, 0.10**2])
    w = riskmodel.risk_parity(cov)
    assert w == pytest.approx([10 / 12, 2 / 12])


def _nav_db(prices: pd.DataFrame) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    long = prices.stack().rename("nav").reset_index()
    long.columns = ["date", "isin", "nav"]
    long["date"] = long["date"].dt.strftime("%Y-%m-%d")
    long.to_sql("nav", con, index=False)
    return con


def test_weekly_returns_handles_gaps():
    days = pd.bdate_range("2023-01-02", "2026-06-30")
    rng = np.random.default_rng(1)
    prices = pd.DataFrame(
        {k: 100 * np.exp(np.cumsum(rng.normal(0, 0.005, len(days)))) for k in "ABC"}, index=days
    )
    gap = (days >= "2024-03-01") & (days < "2024-04-01")  # a missing monthly file: everybody
    prices.loc[gap] = np.nan
    own = (days >= "2025-01-01") & (days < "2025-02-01")  # C alone misses a month
    prices.loc[own, "C"] = np.nan
    rets = riskmodel.weekly_returns(_nav_db(prices), ["A", "B", "C"])
    assert list(rets.columns) == ["A", "B"]  # C dropped: more than 2 own missing weeks
    assert not rets.isna().any().any()
    in_gap = (rets.index > "2024-03-01") & (rets.index <= "2024-04-05")
    assert not in_gap.any()  # gap weeks and the first week after them are gone
    assert rets.abs().max().max() < 0.1  # no return spans the whole gap


# ---------------------------------------------------------------- portfolios


def synthetic_market(seed: int = 7) -> tuple[pd.DataFrame, pd.DataFrame]:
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
                policy_name=f"FUND {isin}",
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


@pytest.fixture(scope="module")
def market():
    return synthetic_market()


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_portfolio_respects_level_rules(market, level):
    universe, rets = market
    p = pf.build(level, universe, rets)
    rule = pf.LEVELS[level]
    weights = {h.isin: h.weight for h in p.holdings}
    assert sum(p.block_weights.values()) == pytest.approx(1.0)
    assert sum(weights.values()) == pytest.approx(1.0, abs=1e-3)  # rounded to 4 decimals
    assert rule.equity[0] - 1e-9 <= p.block_weights[cat.EQUITY] <= rule.equity[1] + 1e-9
    assert p.block_weights[cat.MONEY] == rule.money
    for block, bw in p.block_weights.items():
        held = sum(h.weight for h in p.holdings if h.block == block)
        assert held == pytest.approx(bw, abs=1e-3)
    assert {h.block for h in p.holdings} <= set(pf.BLOCKS)


def test_picking_rules(market):
    universe, rets = market
    p = pf.build(5, universe, rets)
    picked = {h.isin for h in pf.build(3, universe, rets).holdings}
    assert "E01" in picked  # cheapest eligible equity fund
    assert "E02" not in picked  # near duplicate of E01 (correlation ≥ 0.90)
    assert "E03" not in picked  # same group as E01 inside the equity block
    assert "E04" not in picked  # entry fee
    assert "E05" not in picked  # does not move with the equity market
    assert "B02" not in picked  # volatility below the bond floor
    assert "X01" not in picked  # mixed funds are not building blocks
    groups = pd.Series([universe.at[i, "manager_group"] for i in picked])
    assert groups.value_counts().max() <= pf.MAX_PER_GROUP
    assert all(h.reason.startswith("#") for h in p.holdings)


def test_higher_level_means_more_equity_and_risk(market):
    universe, rets = market
    built = [pf.build(level, universe, rets) for level in range(1, 6)]
    equity = [p.block_weights[cat.EQUITY] for p in built]
    vols = [p.expected_vol for p in built]
    assert equity == sorted(equity)
    assert vols == sorted(vols)


def test_esg_preference_is_flagged_not_silently_dropped(market):
    universe, rets = market
    assert not any("ESG" in n for n in pf.build(3, universe, rets).notes)
    notes = pf.build(3, universe, rets, esg_preference="promotes_esg").notes
    assert any(n.startswith("ESG preference recorded but not applied") for n in notes)


def test_empty_block_is_an_error(market):
    universe, rets = market
    with pytest.raises(ValueError, match="money_market"):
        pf.build(3, universe[universe["asset_class"] != cat.MONEY], rets)


# ---------------------------------------------------------------- backtest


def _prices(**cols) -> pd.DataFrame:
    days = pd.bdate_range("2024-01-01", periods=len(next(iter(cols.values()))))
    return pd.DataFrame(cols, index=days, dtype=float)


def test_available_weights_hand_over_inside_block_then_across_blocks():
    target = pd.Series({"E1": 0.3, "E2": 0.3, "B1": 0.4})
    blocks = pd.Series({"E1": cat.EQUITY, "E2": cat.EQUITY, "B1": cat.BOND})
    w = bt.available_weights(target, blocks, pd.Series({"E1": True, "E2": False, "B1": True}))
    assert w.to_dict() == pytest.approx({"E1": 0.6, "B1": 0.4})  # E2's weight stays in equity
    w = bt.available_weights(target, blocks, pd.Series({"E1": True, "E2": True, "B1": False}))
    assert w.to_dict() == pytest.approx({"E1": 0.5, "E2": 0.5})  # no bond fund: equity takes all


def test_replay_single_fund_follows_its_price():
    prices = _prices(A=[100, 110, 99, 121])
    value = bt.replay(prices, pd.Series({"A": 1.0}), pd.Series({"A": cat.EQUITY}))
    assert value.tolist() == pytest.approx([1.0, 1.1, 0.99, 1.21])


def test_replay_rebalances_at_quarter_end():
    # A doubles in March, B is flat. Without rebalancing A would be 2/3 of the portfolio in April;
    # with the 31 March rebalance it is back to 1/2, so A's April fall hurts less.
    days = pd.bdate_range("2024-03-28", "2024-04-03")  # Thu 28 Mar, Fri 29, Mon 1 Apr, ...
    a = [1.0, 2.0, 2.0, 1.0, 1.0]
    prices = pd.DataFrame({"A": a, "B": [1.0] * 5}, index=days)
    target = pd.Series({"A": 0.5, "B": 0.5})
    blocks = pd.Series({"A": cat.EQUITY, "B": cat.BOND})
    value = bt.replay(prices, target, blocks)
    # 28 Mar: 1.0 · 29 Mar (quarter's last weekday): 0.5·2 + 0.5 = 1.5, rebalanced 0.75/0.75
    # 2 Apr: A halves → 0.375 + 0.75 = 1.125 (it would be 1.0 without the rebalance)
    assert value.loc["2024-03-29"] == pytest.approx(1.5)
    assert value.loc["2024-04-02"] == pytest.approx(1.125)


def test_replay_waits_until_every_block_has_a_fund():
    prices = _prices(E=[1, 1.1, 1.2, 1.3], B=[np.nan, np.nan, 1.0, 1.0])
    value = bt.replay(prices, pd.Series({"E": 0.5, "B": 0.5}), pd.Series({"E": "e", "B": "b"}))
    assert value.index[0] == prices.index[2]
