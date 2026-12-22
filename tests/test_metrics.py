"""Metrics (PRIIPs MRM, drawdown, returns), asset classes and universe rules."""

import numpy as np
import pandas as pd
import pytest

from portfolio_builder.funddata import categories as cat
from portfolio_builder.funddata.metrics import class_metrics, max_drawdown, mrm_class, priips_vev
from portfolio_builder.funddata.universe import select_universe


def _weekdays(start: str, years: float) -> list[str]:
    days = pd.bdate_range(start, periods=int(261 * years))
    return [d.date().isoformat() for d in days]


@pytest.mark.parametrize(
    ("vev", "cls"),
    [(0.004, 1), (0.005, 2), (0.049, 2), (0.05, 3), (0.15, 4), (0.25, 5), (0.5, 6), (0.9, 7)],
)
def test_mrm_class_bounds(vev, cls):
    assert mrm_class(vev) == cls


def test_vev_close_to_annual_volatility_for_normal_returns():
    rng = np.random.default_rng(0)
    r = rng.normal(0, 0.01, 261 * 5)  # 1 % a day ≈ 16 % a year
    _, vev = priips_vev(r, 261, 5)
    assert vev == pytest.approx(0.01 * np.sqrt(261), rel=0.05)
    assert mrm_class(vev) == 4


def test_fat_left_tail_raises_vev():
    rng = np.random.default_rng(1)
    r = rng.normal(0, 0.01, 261 * 5)
    crashy = r.copy()
    crashy[::100] -= 0.06  # occasional crashes: negative skew, fat tails
    _, base = priips_vev(r, 261, 5)
    _, worse = priips_vev(crashy, 261, 5)
    assert worse > base


def test_max_drawdown():
    assert max_drawdown(np.array([100, 120, 90, 130, 117])) == pytest.approx(-0.25)


def test_class_metrics_returns_and_minimum_history():
    dates = _weekdays("2021-01-01", 4)
    navs = np.linspace(100, 200, len(dates))  # steady growth, no losses
    m = class_metrics(dates, navs, holding_years=5)
    assert m["ret_ann"] == pytest.approx(2 ** (1 / m["years"]) - 1, rel=1e-6)
    assert m["max_drawdown"] == 0 and not m["suspect"]
    assert m["ret_3y_ann"] is not None and m["ret_1y"] > 0
    short = _weekdays("2024-01-01", 1.5)
    assert class_metrics(short, np.linspace(1, 2, len(short)), 5) is None


def test_suspicious_jump_is_flagged():
    dates = _weekdays("2021-01-01", 3)
    navs = np.full(len(dates), 10.0)
    navs[400:] = 100.0  # ×10 overnight: class reset or data error
    assert class_metrics(dates, navs, 5)["suspect"]


def test_asset_class_rules():
    assert cat.fix_label("De Garantáa Parcial") == "De Garantía Parcial"
    assert cat.asset_class("Renta Fija Euro", "X RENTA FIJA, FI", 2.0) == (cat.BOND, "cnmv")
    assert cat.asset_class("De Garantáa Parcial", "X", 3.0) == (cat.GUARANTEED, "cnmv")
    assert cat.asset_class("Global", "X", 12.0) == (cat.EQUITY, "cnmv+volatility")
    # label 3+ steps away from behaviour → trust prices
    assert cat.asset_class("Renta Fija Euro", "X", 19.0) == (
        cat.EQUITY,
        "volatility (label inconsistent)",
    )
    # 2 steps is normal behaviour, not a wrong label: dollar or long-duration bond funds move
    # 7–8 % a year, cautious mixed equity funds 3 % (they still hold equity)
    assert cat.asset_class("Renta Fija Internacional", "X DOLAR, FI", 7.5) == (cat.BOND, "cnmv")
    assert cat.asset_class("Renta Fija Euro", "X DEUDA PUBLICA 7-10, FI", 7.0)[0] == cat.BOND
    assert cat.asset_class("Renta Variable Mixta Internacional", "X", 3.0)[0] == cat.MIXED_EQUITY
    # missing label → name rules
    assert cat.asset_class(None, "CAIXABANK MONETARIO RENDIMIENTO, FI", 0.2)[0] == cat.MONEY
    assert cat.asset_class(None, "BANKINTER OBJETIVO ENERO 2027, FI", 1.0)[0] == cat.TARGET
    # a year in the name beats a plain bond label (43 such funds slipped into the M2 universe)
    assert cat.asset_class("Renta Fija Euro", "X RENTA FIJA 2027, FI", 1.5) == (
        cat.TARGET,
        "name (dated fund)",
    )
    assert cat.asset_class("Renta Variable Mixta Euro", "X DESTINO 2040, FI", 9.0)[0] == cat.TARGET
    assert (
        cat.asset_class("Garantizado de Rendimiento Fijo", "X 2026 GARANTIZADO, FI", 1.0)[0]
        == cat.GUARANTEED
    )
    assert cat.asset_class(None, "BBVA BOLSA ÍNDICE EURO, FI", 15.0) == (cat.EQUITY, "name")
    # umbrella with a copied label → ignore it, use the sub-fund name
    assert cat.asset_class(
        "Renta Variable Internacional",
        "BANKINTER FONDO INTELIGENTE RENTA FIJA CORTO PLAZO",
        0.4,
        trust_label=False,
    ) == (cat.MONEY, "name")
    assert cat.asset_class(None, "FONDO SIN PISTAS, FI", 6.0) == (cat.MIXED_BOND, "volatility")


def test_select_universe_filters_and_one_class_per_subfund():
    base = dict(
        last_seen="202608",
        end="2026-08-31",
        years=5.0,
        currency="EUR",
        suspect=False,
        asset_class=cat.EQUITY,
        aum=20e6,
        holders=100,
        ter=1.0,
    )
    rows = [
        {**base, "isin": "A1", "subfund_id": "S1", "holders": 5000},  # retail class: kept
        {**base, "isin": "A2", "subfund_id": "S1", "holders": 10},  # same sub-fund: dropped
        {**base, "isin": "B1", "subfund_id": "S2", "last_seen": "202401"},  # dead fund
        {**base, "isin": "C1", "subfund_id": "S3", "years": 2.5},  # too short
        {**base, "isin": "D1", "subfund_id": "S4", "aum": 3e6},  # too small
        {**base, "isin": "E1", "subfund_id": "S5", "asset_class": cat.GUARANTEED},
        {**base, "isin": "F1", "subfund_id": "S6", "end": "2026-05-29"},  # stale prices
        {**base, "isin": "G1", "subfund_id": "S7", "suspect": True},
    ]
    df = pd.DataFrame(rows).set_index("isin")
    df.attrs["end"] = "2026-08-31"
    uni, steps = select_universe(df)
    assert list(uni.index) == ["A1"]
    assert steps["universe"] == 1 and steps["other classes of the same sub-fund"] == 1
