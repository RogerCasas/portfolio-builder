"""
Risk and return metrics per share class (P5-M2 slice 2).

PLAN
  1. Take the last 5 years of weekday NAVs of a class (the PRIIPs look-back) and compute log
     returns r_t = ln(P_t / P_{t-1}).
  2. From them: annualised return and volatility, maximum drawdown, and the PRIIPs market-risk
     measure (MRM): Cornish-Fisher VaR at 97.5 % over the holding period → VaR-equivalent
     volatility (VEV) → class 1–7. Source: Delegated Regulation (EU) 2017/653, Annex II Part 1
     (paras 2, 10–13): daily data, ≥ 2 years; log returns; VaR from the moments of the return
     distribution; VEV = (sqrt(3.842 − 2·VaR) − 1.96) / sqrt(T).
  3. Flag suspicious series (a one-day move above 25 %: usually a share-class reset or data error),
     so they can be left out of the investable universe instead of distorting it.
  This is our own estimate from public prices. The official SRI in a KID also adds a credit-risk
  class and the manager's judgement, so small differences are expected (validated in
  scripts/build_metrics.py against KIDs).
"""

import math

import numpy as np

# MRM class upper bounds on VEV (fractions): <0.5 % → 1, <5 % → 2, <12 % → 3, <20 % → 4,
# <30 % → 5, <80 % → 6, otherwise 7 (Annex II Part 1, para 2).
MRM_BOUNDS = [0.005, 0.05, 0.12, 0.20, 0.30, 0.80]
MIN_YEARS = 2.0  # PRIIPs minimum for daily data
JUMP_LIMIT = 0.25  # |daily log return| above this = suspicious series


def mrm_class(vev: float) -> int:
    for cls, bound in enumerate(MRM_BOUNDS, start=1):
        if vev < bound:
            return cls
    return 7


# GOAL:   PRIIPs Category 2 VaR and VEV from daily log returns.
# HOW:    moments of the returns: sigma (std), mu1 (skewness), mu2 (excess kurtosis); N = number of
#         trading periods in the holding period T. Cornish-Fisher VaR in return space:
#           VaR = sigma*sqrt(N)*(-1.96 + 0.474*mu1/sqrt(N) - 0.0687*mu2/N + 0.146*mu1^2/N)
#                 - 0.5*sigma^2*N
#         then VEV = (sqrt(3.842 - 2*VaR) - 1.96) / sqrt(T).
# RESULT: (var_return_space, vev). For normal returns VEV ≈ annualised volatility.
def priips_vev(
    returns: np.ndarray, periods_per_year: float, holding_years: float
) -> tuple[float, float]:
    r = returns - returns.mean()
    sigma = r.std(ddof=0)
    if sigma == 0:
        return 0.0, 0.0
    mu1 = float((r**3).mean() / sigma**3)
    mu2 = float((r**4).mean() / sigma**4 - 3.0)
    n = periods_per_year * holding_years
    var = (
        sigma
        * math.sqrt(n)
        * (-1.96 + 0.474 * mu1 / math.sqrt(n) - 0.0687 * mu2 / n + 0.146 * mu1**2 / n)
        - 0.5 * sigma**2 * n
    )
    vev = (math.sqrt(3.842 - 2 * var) - 1.96) / math.sqrt(holding_years)
    return var, vev


def max_drawdown(prices: np.ndarray) -> float:
    """Worst fall from a previous peak, as a negative fraction (e.g. -0.34 = -34 %)."""
    peaks = np.maximum.accumulate(prices)
    return float((prices / peaks - 1.0).min())


# GOAL:   every number the selection and the explanations need, for one class.
# HOW:    dates (ISO strings, sorted) + NAVs → returns; periods per year measured from the data
#         (weekdays with holidays ≈ 255–261), so annualising never assumes a calendar.
# RESULT: dict of metrics, or None when there is less than MIN_YEARS of data.
def class_metrics(dates: list[str], navs: np.ndarray, holding_years: float) -> dict | None:
    if len(navs) < 3:
        return None
    d0, d1 = np.datetime64(dates[0]), np.datetime64(dates[-1])
    years = float((d1 - d0) / np.timedelta64(1, "D")) / 365.25
    if years < MIN_YEARS:
        return None
    rets = np.diff(np.log(navs))
    ppy = len(rets) / years

    def ann_return(k_years: float) -> float | None:
        if years + 1e-9 < k_years:
            return None
        start = np.datetime64(dates[-1]) - np.timedelta64(int(round(k_years * 365.25)), "D")
        i = int(np.searchsorted(np.array(dates, dtype="datetime64[D]"), start))
        return float((navs[-1] / navs[i]) ** (1 / k_years) - 1)

    var, vev = priips_vev(rets, ppy, holding_years)
    return {
        "start": dates[0],
        "end": dates[-1],
        "years": round(years, 2),
        "n_returns": len(rets),
        "ret_ann": float((navs[-1] / navs[0]) ** (1 / years) - 1),
        "ret_1y": ann_return(1),
        "ret_3y_ann": ann_return(3),
        "vol_ann": float(rets.std(ddof=1) * math.sqrt(ppy)),
        "max_drawdown": max_drawdown(navs),
        "var_priips": var,
        "vev": vev,
        "mrm": mrm_class(vev),
        "suspect": bool(np.abs(rets).max() > JUMP_LIMIT),
    }
