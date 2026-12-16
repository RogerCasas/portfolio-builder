"""
From the fund store to an investable universe (P5-M2 slice 2).

PLAN
  1. compute_metrics(): for every share class with ≥ 2 years of prices in the last 5 years,
     compute metrics.class_metrics(), assign an asset class (categories.asset_class) and the
     PRIIPs MRM class with a holding period that fits that asset class.
  2. select_universe(): keep what a model portfolio can actually hold, one class per sub-fund.
  3. validate_against_kids(): compare our MRM class with the SRI printed in real KIDs.
  Each step returns a pandas DataFrame; scripts/build_metrics.py saves them into the store.
"""

import sqlite3

import numpy as np
import pandas as pd

from portfolio_builder.funddata import categories as cat
from portfolio_builder.funddata.metrics import class_metrics, mrm_class, priips_vev

LOOKBACK_YEARS = 5
# Holding period (years) used for the PRIIPs VEV, per asset class. KIDs set it per fund; here a
# typical value per class (the VEV barely changes with T for fund-like return distributions).
HOLDING_YEARS = {
    cat.MONEY: 1,
    cat.BOND: 3,
    cat.MIXED_BOND: 3,
    cat.ABSOLUTE: 3,
    cat.TARGET: 3,
    cat.GUARANTEED: 3,
    cat.MIXED_EQUITY: 5,
    cat.EQUITY: 5,
    cat.GLOBAL: 5,
}

# Universe rules (decided 2026-12-16; see the P5 decisions log)
MIN_HISTORY_YEARS = 3.0  # more than the PRIIPs minimum, so 2022's bond crash is in every series
MIN_SUBFUND_AUM = 10e6  # euros, all classes of the sub-fund together
MAX_STALE_DAYS = 31  # last price must be within a month of the newest date in the store
EXCLUDED_CLASSES = {cat.GUARANTEED, cat.TARGET}


def _class_info(con: sqlite3.Connection) -> pd.DataFrame:
    # GOAL: one row per class with identity, category, latest size and latest fees.
    # HOW:  joins on the store tables; "latest" = max period per class.
    return pd.read_sql(
        """
        SELECT c.isin, c.subfund_id, c.class_name, c.currency, f.fund_id, f.name AS fund_name,
               s.name AS subfund_name,
               f.manager, f.manager_group, f.last_seen, s.category, s.fund_type,
               m.aum, m.holders, x.ter_12m AS ter, x.entry_fee_max, x.exit_fee_max
        FROM share_classes c
        JOIN subfunds s USING (subfund_id)
        JOIN funds f ON f.fund_id = s.fund_id
        LEFT JOIN class_month m ON m.isin = c.isin
             AND m.period = (SELECT max(period) FROM class_month WHERE isin = c.isin)
        LEFT JOIN class_facts x ON x.isin = c.isin
             AND x.period = (SELECT max(period) FROM class_facts WHERE isin = c.isin)
        """,
        con,
    )


# GOAL:   metrics + asset class + MRM for every class with enough history.
# HOW:    read the last 5 years of NAVs once, group by ISIN, compute per group.
# RESULT: DataFrame indexed by isin (class info + metrics + asset_class, class_source, mrm).
def compute_metrics(con: sqlite3.Connection) -> pd.DataFrame:
    end = con.execute("SELECT max(date) FROM nav").fetchone()[0]
    start = (pd.Timestamp(end) - pd.DateOffset(years=LOOKBACK_YEARS)).date().isoformat()
    nav = pd.read_sql(
        "SELECT isin, date, nav FROM nav WHERE date >= ? ORDER BY isin, date", con, params=[start]
    )
    info = _class_info(con).set_index("isin")
    # Umbrella guard (see categories.py): all sub-funds of a multi-sub-fund fund share one label.
    sub = info.drop_duplicates("subfund_id")[["subfund_id", "fund_id", "category"]]
    g = sub.groupby("fund_id")["category"].agg(["size", "nunique"])
    copied = set(g[(g["size"] > 1) & (g["nunique"] <= 1)].index)
    info["label_trusted"] = ~info["fund_id"].isin(copied)
    # Sub-fund names carry the real policy in umbrellas ("BISSAN/LARGO PLAZO"), so name rules
    # look at fund + sub-fund name.
    info["policy_name"] = info["fund_name"].fillna("") + " " + info["subfund_name"].fillna("")
    rows = []
    for isin, g in nav.groupby("isin", sort=False):
        m = class_metrics(g["date"].tolist(), g["nav"].to_numpy(), holding_years=5)
        if m is None:
            continue
        known = isin in info.index
        name = info.at[isin, "policy_name"] if known else ""
        category = info.at[isin, "category"] if known else None
        trusted = bool(info.at[isin, "label_trusted"]) if known else True
        ac, source = cat.asset_class(category, name, m["vol_ann"] * 100, trust_label=trusted)
        t = HOLDING_YEARS.get(ac, 5)
        if t != 5:  # recompute VEV with the asset class's holding period
            rets = np.diff(np.log(g["nav"].to_numpy()))
            m["var_priips"], m["vev"] = priips_vev(rets, m["n_returns"] / m["years"], t)
            m["mrm"] = mrm_class(m["vev"])
        rows.append(
            {"isin": isin, **m, "asset_class": ac, "class_source": source, "holding_years": t}
        )
    metrics = pd.DataFrame(rows).set_index("isin")
    out = info.join(metrics, how="inner")
    out["category"] = out["category"].map(cat.fix_label)
    out.attrs["end"] = end
    return out


# GOAL:   the funds a model portfolio may hold.
# HOW:    alive + fresh prices + ≥ 3 years + EUR + not suspicious + sub-fund ≥ €10 M + not
#         guaranteed/target-maturity; then ONE class per sub-fund: the one with most unitholders
#         (the retail class in practice), ties → lowest TER.
# RESULT: (universe DataFrame, dict with how many classes each rule removed).
def select_universe(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    end = pd.Timestamp(df.attrs.get("end") or df["end"].max())
    latest_period = df["last_seen"].max()
    steps: dict[str, int] = {"classes with metrics": len(df)}

    def keep(mask: pd.Series, label: str) -> None:
        nonlocal df
        steps[label] = int((~mask).sum())
        df = df[mask]

    keep(df["last_seen"] == latest_period, "fund no longer registered")
    keep((end - pd.to_datetime(df["end"])).dt.days <= MAX_STALE_DAYS, "no recent price")
    keep(df["years"] >= MIN_HISTORY_YEARS, f"< {MIN_HISTORY_YEARS:g} years of prices")
    keep(df["currency"].fillna("EUR") == "EUR", "not in euros")
    keep(~df["suspect"], "suspicious price jump")
    keep(~df["asset_class"].isin(EXCLUDED_CLASSES), "guaranteed / target maturity")
    sub_aum = df.groupby("subfund_id")["aum"].transform("sum")
    keep(sub_aum >= MIN_SUBFUND_AUM, "sub-fund under €10 M")
    df = df.assign(_h=df["holders"].fillna(0), _t=df["ter"].fillna(99))
    df = df.sort_values(["subfund_id", "_h", "_t"], ascending=[True, False, True])
    before = len(df)
    df = df.drop_duplicates("subfund_id").drop(columns=["_h", "_t"])
    steps["other classes of the same sub-fund"] = before - len(df)
    steps["universe"] = len(df)
    return df, steps


# GOAL:   honest accuracy numbers for our risk class and our yearly cost.
# HOW:    for funds with a KID (ISIN, SRI, RHP, ongoing costs): recompute the VEV with the KID's
#         own holding period and compare MRM with the printed SRI; compare ter_12m (CNMV) with
#         the KID's ongoing costs.
# RESULT: DataFrame (isin, fund, sri, mrm, diff, kid_cost, ter_12m) + agreement stats.
def validate_against_kids(con: sqlite3.Connection, kids: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    end = con.execute("SELECT max(date) FROM nav").fetchone()[0]
    start = (pd.Timestamp(end) - pd.DateOffset(years=LOOKBACK_YEARS)).date().isoformat()
    rows = []
    for k in kids.itertuples():
        g = pd.read_sql(
            "SELECT date, nav FROM nav WHERE isin=? AND date>=? ORDER BY date",
            con,
            params=[k.isin, start],
        )
        m = class_metrics(g["date"].tolist(), g["nav"].to_numpy(), float(k.rhp_years))
        if m is None:
            continue
        ter = con.execute(
            "SELECT ter_12m FROM class_facts WHERE isin=? ORDER BY period DESC LIMIT 1", [k.isin]
        ).fetchone()
        rows.append(
            {
                "isin": k.isin,
                "fund": k.fund,
                "sri": int(k.sri),
                "mrm": m["mrm"],
                "vev_pct": round(m["vev"] * 100, 2),
                "years": m["years"],
                "kid_cost": float(k.ongoing_costs_pct),
                "ter_12m": ter[0] if ter else None,
            }
        )
    res = pd.DataFrame(rows)
    if res.empty:
        return res, {"n": 0}
    res["diff"] = res["mrm"] - res["sri"]
    cost_gap = (res["ter_12m"] - res["kid_cost"]).abs().dropna()
    stats = {
        "n": len(res),
        "exact": float((res["diff"] == 0).mean()),
        "within_1": float((res["diff"].abs() <= 1).mean()),
        "cost_n": len(cost_gap),
        "cost_median_gap": float(cost_gap.median()),
        "cost_within_0_1": float((cost_gap <= 0.1).mean()),
    }
    return res, stats
