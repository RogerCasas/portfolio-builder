"""
Backtest of the model portfolios (P5-M4 slice 2): how would today's portfolios have behaved?

PLAN
  1. Daily prices of the holdings from the store, forward-filled over holidays and store gaps.
  2. Replay: start with the target weights, let them drift with prices day by day, and reset them
     to target at every quarter end (a common, cheap rebalancing rule). A fund without prices yet
     (it launched later) hands its weight to the other funds of its block; if the whole block is
     missing, the other blocks share it.
  3. Statistics on the replayed value: yearly return, volatility, worst fall, each calendar year,
     and the PRIIPs risk class of the series (same method as for single funds).
  4. Comparison: the median fund of the comparable CNMV class over the same dates (money/bond
     for level 1, mixed bond for 2, mixed equity for 3–4, equity for 5).

HONESTY NOTES (repeated in the README and the output)
  - Look-ahead: the funds were picked with data up to the end of the store, and only funds that
    still exist today can be picked (survivorship). The backtest shows how the rules' portfolio
    behaved, not what an investor could have earned by applying them in 2020.
  - The comparison funds are survivors too, so both sides share that bias.
  - NAVs are net of the funds' own costs; no platform or advice fee is deducted.
"""

import sqlite3
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from portfolio_builder.funddata import categories as cat
from portfolio_builder.funddata.metrics import class_metrics, max_drawdown
from portfolio_builder.portfolio import Portfolio

PEER_CLASS = {
    1: cat.BOND,
    2: cat.MIXED_BOND,
    3: cat.MIXED_EQUITY,
    4: cat.MIXED_EQUITY,
    5: cat.EQUITY,
}
HOLDING_YEARS = {1: 1, 2: 3, 3: 5, 4: 5, 5: 5}  # for the PRIIPs class of the replayed series


@dataclass
class BacktestResult:
    level: int
    start: str
    end: str
    ret_ann: float
    vol_ann: float
    max_drawdown: float
    mrm: int
    calendar: dict[str, float]  # year → return (partial first/last years marked by start/end)
    peer_class: str
    peer_n: int
    peer_ret_ann: float
    peer_vol_ann: float
    peer_max_drawdown: float

    def to_dict(self) -> dict:
        return asdict(self)


# GOAL:   one table of daily prices, one column per fund, weekdays only.
# HOW:    pivot the NAV rows, reindex to every weekday between the first and last date, carry the
#         last price forward (holidays, the missing March 2024 file). Before a fund's first price
#         the column stays NaN, so the replay knows it did not exist yet.
# RESULT: DataFrame (index = weekdays, columns = ISINs).
def daily_prices(
    con: sqlite3.Connection, isins: list[str], start: str | None = None
) -> pd.DataFrame:
    marks = ",".join("?" * len(isins))
    nav = pd.read_sql(
        f"SELECT isin, date, nav FROM nav WHERE isin IN ({marks})"
        + (" AND date >= ?" if start else ""),
        con,
        params=[*isins, start] if start else isins,
        parse_dates=["date"],
    )
    prices = nav.pivot(index="date", columns="isin", values="nav")
    days = pd.bdate_range(prices.index.min(), prices.index.max())
    return prices.reindex(days).ffill()


# GOAL:   the weights to hold after a rebalance, given which funds exist on that day.
# HOW:    inside each block, the target weights of the funds that have a price, scaled up to the
#         block's full weight; blocks with no fund at all hand their weight to the other blocks in
#         proportion to their size.
# RESULT: Series isin → weight (sums to 1), only funds with a price.
def available_weights(target: pd.Series, blocks: pd.Series, has_price: pd.Series) -> pd.Series:
    live = target[has_price[target.index]]
    if live.empty:
        raise ValueError("no fund has a price on this date")
    block_target = target.groupby(blocks).sum()
    block_live = live.groupby(blocks[live.index]).sum()
    scaled = live * (
        block_target[blocks[live.index]].to_numpy() / block_live[blocks[live.index]].to_numpy()
    )
    return scaled / scaled.sum()


# GOAL:   the value of 1 € invested in the portfolio, day by day.
# HOW:    start on the first day at least one fund of every block has a price (or, if a block
#         never has one, the first day any fund has); hold units, value them at each day's
#         prices; at each quarter's last weekday (and when a new fund appears) reset to target.
# RESULT: Series (index = weekdays) starting at 1.0.
def replay(prices: pd.DataFrame, target: pd.Series, blocks: pd.Series) -> pd.Series:
    has = prices.notna()
    block_has = has.T.groupby(blocks[prices.columns]).any().T
    full = block_has.all(axis=1)
    start = full.idxmax() if full.any() else has.any(axis=1).idxmax()
    prices = prices.loc[start:]
    has = has.loc[start:]
    quarter_ends = set(prices.groupby(prices.index.to_period("Q")).tail(1).index)

    value = 1.0
    w = available_weights(target, blocks, has.iloc[0])
    units = value * w / prices.iloc[0][w.index]
    out = []
    for day, row in prices.iterrows():
        value = float((units * row[units.index]).sum())
        out.append(value)
        appeared = has.loc[day, target.index].sum() > len(units)
        if day in quarter_ends or appeared:
            w = available_weights(target, blocks, has.loc[day])
            units = value * w / row[w.index]
    return pd.Series(out, index=prices.index, name="value")


def _stats(series: pd.Series, holding_years: float) -> dict:
    s = series.dropna()
    return class_metrics([d.strftime("%Y-%m-%d") for d in s.index], s.to_numpy(), holding_years)


# GOAL:   the backtest of one portfolio, with its peer comparison.
# HOW:    replay the target weights; class_metrics() on the result (return, volatility, PRIIPs
#         class); calendar-year returns; peers = universe funds of PEER_CLASS with a price on the
#         replay's first day, each measured over the same dates, median taken per statistic.
# RESULT: BacktestResult.
def run(con: sqlite3.Connection, p: Portfolio, universe: pd.DataFrame) -> BacktestResult:
    target = pd.Series({h.isin: h.weight for h in p.holdings})
    target = target / target.sum()
    blocks = pd.Series({h.isin: h.block for h in p.holdings})
    value = replay(daily_prices(con, list(target.index)), target, blocks)
    m = _stats(value, HOLDING_YEARS[p.level])

    yearly = value.groupby(value.index.year).last()
    first = pd.Series([value.iloc[0]], index=[value.index[0].year - 1])
    calendar = (pd.concat([first, yearly]).pct_change().dropna()).round(4)

    peer_class = PEER_CLASS[p.level]
    peers = list(universe.index[universe["asset_class"] == peer_class])
    start = value.index[0].strftime("%Y-%m-%d")
    peer_prices = daily_prices(con, peers, start=start).reindex(value.index).ffill()
    peer_prices = peer_prices.loc[:, peer_prices.iloc[0].notna()]
    peer_stats = [_stats(peer_prices[c], HOLDING_YEARS[p.level]) for c in peer_prices.columns]
    peer_dd = [max_drawdown(peer_prices[c].to_numpy()) for c in peer_prices.columns]
    peer_stats = [s for s in peer_stats if s]

    return BacktestResult(
        level=p.level,
        start=m["start"],
        end=m["end"],
        ret_ann=round(m["ret_ann"], 4),
        vol_ann=round(m["vol_ann"], 4),
        max_drawdown=round(m["max_drawdown"], 4),
        mrm=m["mrm"],
        calendar={str(k): float(v) for k, v in calendar.items()},
        peer_class=peer_class,
        peer_n=len(peer_stats),
        peer_ret_ann=round(float(np.median([s["ret_ann"] for s in peer_stats])), 4),
        peer_vol_ann=round(float(np.median([s["vol_ann"] for s in peer_stats])), 4),
        peer_max_drawdown=round(float(np.median(peer_dd)), 4),
    )
