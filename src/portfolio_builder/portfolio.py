"""
Model portfolio for a risk level (P5-M4): allocation bands → fund picks → weights.

PLAN
  1. Three building blocks only: money market, bonds, equity. Mixed and absolute-return funds are
     portfolios themselves; holding them would hide the real equity share behind a label, and the
     bands below could not be checked. (They stay in the universe for later comparisons.)
  2. Each level has an equity BAND, a fixed money-market share (cash for the short term) and a
     TARGET VOLATILITY. The bonds take whatever is left.
  3. Fund picks per block, by rules a person can check: no entry or exit fees, cheapest first,
     one fund per management group in a block (two at most in the whole portfolio), and no fund
     that moves almost exactly like one already picked (weekly correlation ≥ 0.90). Bonds must
     actually take some rate/credit risk (volatility 1.5–6 %); equity funds must move with the
     broad equity market (correlation ≥ 0.80 with the block average), which keeps single-country
     and sector funds out.
  4. Weights: inside each block, equal risk contribution on a Ledoit-Wolf covariance (riskmodel.py).
     Across blocks: the equity share is the point in the level's band whose expected volatility is
     closest to the level's target (ties → the lower equity share).
  5. Everything the user should know goes into the result: why each fund, expected volatility,
     total yearly cost, and any adaptation (e.g. an ESG preference we cannot honour).
"""

import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Any, NamedTuple

import numpy as np
import pandas as pd

from portfolio_builder import riskmodel
from portfolio_builder.funddata import categories as cat
from portfolio_builder.scoring import LEVEL_NAMES

BLOCKS = (cat.EQUITY, cat.BOND, cat.MONEY)  # picking order: equity has the most choice to spoil


@dataclass(frozen=True)
class LevelRule:
    equity: tuple[float, float]  # allowed equity share (min, max)
    money: float  # fixed money-market share
    target_vol: float  # annual volatility the equity share is tuned to


# GOAL:   what each risk level may hold.
# HOW:    equity bands follow common "conservative → aggressive" model-portfolio practice.
#         Target volatilities: the volatility of a mid-band portfolio on the real store (median
#         bond fund ~2.6 % a year, diversified equity block ~13.5 %), rounded. A first try with
#         higher targets (2/4/7/10/13 %) pushed every level to the top of its band, so the target
#         never steered anything (M4 decisions in TRACK.md). When markets get calmer the equity
#         share moves up inside the band, when they get wilder it moves down; the band itself
#         never moves.
# RESULT: LEVELS[level] → LevelRule.
LEVELS = {
    1: LevelRule(equity=(0.00, 0.10), money=0.40, target_vol=0.015),
    2: LevelRule(equity=(0.10, 0.30), money=0.20, target_vol=0.03),
    3: LevelRule(equity=(0.30, 0.55), money=0.10, target_vol=0.06),
    4: LevelRule(equity=(0.55, 0.80), money=0.05, target_vol=0.09),
    5: LevelRule(equity=(0.80, 1.00), money=0.00, target_vol=0.12),
}


@dataclass(frozen=True)
class BlockRule:
    n_funds: int
    min_vol: float | None = None
    max_vol: float | None = None
    min_market_corr: float | None = None  # correlation with the block's average return


BLOCK_RULES = {
    cat.EQUITY: BlockRule(n_funds=4, min_market_corr=0.80),
    cat.BOND: BlockRule(n_funds=3, min_vol=0.015, max_vol=0.06),
    cat.MONEY: BlockRule(n_funds=2),
}
MAX_PAIR_CORR = 0.90  # at or above: "near duplicate" of a fund already picked
MAX_PER_GROUP = 2  # funds from one management group in the whole portfolio
EQUITY_STEP = 0.01  # equity share is searched in 1 % steps


@dataclass
class Holding:
    isin: str
    name: str
    manager: str
    block: str
    weight: float
    ter: float
    vol: float
    reason: str
    rank: int  # position in the block's cheapest-first list
    n_eligible: int  # funds that passed the block's filters
    max_corr: float | None  # highest correlation with funds picked before it in the block


@dataclass
class Portfolio:
    level: int
    level_name: str
    block_weights: dict[str, float]
    holdings: list[Holding]
    expected_vol: float
    target_vol: float
    ter: float  # weighted yearly cost, %
    data_end: str
    shrinkage: float
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# GOAL:   the funds a block may choose from, before picking.
# HOW:    universe rows of the block's asset class, without entry/exit fees, with a known TER,
#         with weekly returns over the full window, inside the block's volatility range and
#         (equity) moving with the block's average.
# RESULT: DataFrame of candidates, cheapest first (ties → larger fund), with market correlation.
def candidates(universe: pd.DataFrame, rets: pd.DataFrame, block: str) -> pd.DataFrame:
    rule = BLOCK_RULES[block]
    df = universe[universe["asset_class"] == block]
    df = df[(df["entry_fee_max"].fillna(0) == 0) & (df["exit_fee_max"].fillna(0) == 0)]
    df = df[df["ter"].notna() & df.index.isin(rets.columns)]
    if rule.min_vol is not None:
        df = df[df["vol_ann"] >= rule.min_vol]
    if rule.max_vol is not None:
        df = df[df["vol_ann"] <= rule.max_vol]
    block_rets = rets[df.index]
    market_corr = block_rets.corrwith(block_rets.mean(axis=1))
    df = df.assign(market_corr=market_corr)
    if rule.min_market_corr is not None:
        df = df[df["market_corr"] >= rule.min_market_corr]
    return df.sort_values(["ter", "aum"], ascending=[True, False])


# GOAL:   pick the block's funds, greedily, and say why each one was taken.
# HOW:    walk the cheapest-first list; skip a fund if its management group already has a fund in
#         this block or MAX_PER_GROUP in the portfolio, or if it correlates ≥ MAX_PAIR_CORR with a
#         fund already picked in this block. Stop at n_funds.
# RESULT: list of Pick (isin, reason text, rank, eligible count, max correlation);
#         group_count is updated in place.
class Pick(NamedTuple):
    isin: str
    reason: str
    rank: int
    n_eligible: int
    max_corr: float | None


def pick(
    cands: pd.DataFrame, rets: pd.DataFrame, block: str, group_count: dict[str, int]
) -> list[Pick]:
    picked: list[Pick] = []
    block_groups: set[str] = set()
    corr = rets[cands.index].corr()
    for rank, (isin, row) in enumerate(cands.iterrows(), start=1):
        group = row["manager_group"] or row["manager"]
        if group in block_groups or group_count.get(group, 0) >= MAX_PER_GROUP:
            continue
        max_c = float(corr.loc[isin, [p.isin for p in picked]].max()) if picked else None
        if max_c is not None and max_c >= MAX_PAIR_CORR:
            continue
        reason = f"#{rank} cheapest of {len(cands)} eligible {block.replace('_', ' ')} funds"
        if max_c is not None:
            reason += f"; max correlation with funds already picked {max_c:.2f}"
        picked.append(Pick(isin, reason, rank, len(cands), max_c))
        block_groups.add(group)
        group_count[group] = group_count.get(group, 0) + 1
        if len(picked) == BLOCK_RULES[block].n_funds:
            break
    return picked


# GOAL:   the equity share inside the band that best matches the level's target volatility.
# HOW:    full-portfolio weights for each equity share e (1 % steps): equity block × e, money
#         block × fixed money share, bond block × the rest; keep the e whose annual volatility is
#         closest to the target (first = lowest e on ties, the prudent side).
# RESULT: (equity share, expected volatility).
def tune_equity(
    rule: LevelRule, inner: dict[str, np.ndarray], order: list[str], cov: np.ndarray
) -> tuple[float, float]:
    lo, hi = rule.equity
    best: tuple[float, float, float] | None = None
    for e in np.arange(lo, hi + EQUITY_STEP / 2, EQUITY_STEP):
        blocks = {cat.EQUITY: e, cat.MONEY: rule.money, cat.BOND: 1 - e - rule.money}
        w = full_weights(blocks, inner, order)
        vol = riskmodel.portfolio_vol(w, cov)
        gap = abs(vol - rule.target_vol)
        if best is None or gap < best[0] - 1e-12:
            best = (gap, round(float(e), 4), vol)
    assert best is not None
    return best[1], best[2]


def full_weights(
    block_weights: dict[str, float], inner: dict[str, np.ndarray], order: list[str]
) -> np.ndarray:
    """Holding weights in `order`, from block weights × weights inside each block."""
    parts = [block_weights[b] * inner[b] for b in BLOCKS if b in inner]
    w = np.concatenate(parts)
    assert len(w) == len(order)
    return w


# GOAL:   the model portfolio for one risk level.
# HOW:    weekly returns for every candidate → picks per block → Ledoit-Wolf covariance of the
#         picks → risk parity inside each block → equity share tuned to the target volatility.
# RESULT: Portfolio (weights sum to 1, equity share inside the band).
def build(
    level: int, universe: pd.DataFrame, rets: pd.DataFrame, esg_preference: str = "none"
) -> Portfolio:
    rule = LEVELS[level]
    group_count: dict[str, int] = {}
    picks: dict[str, list[Pick]] = {}
    for block in BLOCKS:
        picks[block] = pick(candidates(universe, rets, block), rets, block, group_count)
        if not picks[block]:
            raise ValueError(f"no eligible {block} funds in the universe")
    order = [p.isin for b in BLOCKS for p in picks[b]]
    cov, shrink = riskmodel.ledoit_wolf(rets[order].to_numpy())

    inner: dict[str, np.ndarray] = {}
    start = 0
    for block in BLOCKS:
        k = len(picks[block])
        inner[block] = riskmodel.risk_parity(cov[start : start + k, start : start + k])
        start += k

    equity, vol = tune_equity(rule, inner, order, cov)
    block_weights = {cat.EQUITY: equity, cat.BOND: 1 - equity - rule.money, cat.MONEY: rule.money}
    w = full_weights(block_weights, inner, order)
    info = {p.isin: p for b in BLOCKS for p in picks[b]}
    blocks_of = {p.isin: b for b in BLOCKS for p in picks[b]}
    holdings = [
        Holding(
            isin=isin,
            name=universe.at[isin, "policy_name"],
            manager=universe.at[isin, "manager"],
            block=blocks_of[isin],
            weight=round(float(wi), 4),
            ter=float(universe.at[isin, "ter"]),
            vol=round(float(universe.at[isin, "vol_ann"]), 4),
            reason=info[isin].reason,
            rank=info[isin].rank,
            n_eligible=info[isin].n_eligible,
            max_corr=None if info[isin].max_corr is None else round(info[isin].max_corr, 2),
        )
        for isin, wi in zip(order, w, strict=True)
        if wi > 0
    ]
    ter = float(sum(h.weight * h.ter for h in holdings))

    notes = [
        "Model portfolio for learning purposes, built from CNMV open data; not advice.",
        f"Expected volatility {vol:.1%} a year (target {rule.target_vol:.1%}), from the last "
        f"{riskmodel.WINDOW_YEARS} years of weekly returns; past volatility is not a forecast.",
    ]
    if esg_preference != "none":
        notes.append(
            "ESG preference recorded but not applied: the CNMV open files carry no reliable "
            "sustainability (SFDR article 8/9) flag per fund, so no fund could be checked "
            "against it. Under the ESMA suitability guidelines this adaptation must be "
            "explained to the client and recorded."
        )
    return Portfolio(
        level=level,
        level_name=LEVEL_NAMES[level],
        block_weights={k: round(v, 4) for k, v in block_weights.items()},
        holdings=holdings,
        expected_vol=round(vol, 4),
        target_vol=rule.target_vol,
        ter=round(ter, 3),
        data_end=str(rets.index.max().date()),
        shrinkage=round(shrink, 3),
        notes=notes,
    )


def load_inputs(con: sqlite3.Connection) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Universe (indexed by ISIN) and weekly returns of every building-block fund."""
    universe = pd.read_sql("SELECT * FROM universe", con).set_index("isin")
    isins = list(universe.index[universe["asset_class"].isin(BLOCKS)])
    return universe, riskmodel.weekly_returns(con, isins)
