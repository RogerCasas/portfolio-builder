"""
Risk model: weekly returns, a shrunk covariance matrix and risk-parity weights (P5-M4).

PLAN
  1. weekly_returns(): daily NAVs → Friday-to-Friday log returns over a common window.
     Weekly, not daily: many Spanish funds hold US or Asian assets and price them with a one-day
     lag, so daily returns of two similar funds look less related than they are. Weekly returns
     wash most of that out.
  2. ledoit_wolf(): the sample covariance of ~150 weekly returns for 10+ funds is noisy, and an
     optimiser happily exploits that noise. Ledoit & Wolf (2004) pull it towards a simple target
     (same variance for every fund, no correlation) by an amount computed from the data itself.
  3. risk_parity(): weights such that every fund adds the same share of the portfolio's risk
     ("equal risk contribution"). Unlike mean-variance it needs no expected returns, which are the
     input nobody can estimate well.
  4. portfolio_vol(): σ of a weighted portfolio, annualised.
"""

import sqlite3

import numpy as np
import pandas as pd

WEEKS_PER_YEAR = 52
WINDOW_YEARS = 3  # every fund in the universe has ≥ 3 years, so all share one window


# GOAL:   one table of weekly log returns, one column per fund, same dates for all.
# HOW:    read the NAVs of the requested ISINs for the last WINDOW_YEARS, keep the last price of
#         each week (week ending Friday), take log differences.
#         Gaps, two kinds:
#         - store-wide: a whole monthly CNMV file is missing (March 2024 in the real store), so
#           every fund is blank for some weeks. Those weeks, and the first week after them (its
#           return would span the whole gap), are dropped for everybody.
#         - one fund: a fund missing more than 2 of the remaining weeks is dropped (it cannot be
#           compared fairly); a smaller gap counts as a zero return.
# RESULT: DataFrame (index = Friday dates, columns = ISINs) without NaNs.
def weekly_returns(
    con: sqlite3.Connection, isins: list[str], years: float = WINDOW_YEARS
) -> pd.DataFrame:
    end = con.execute("SELECT MAX(date) FROM nav").fetchone()[0]
    start = (pd.Timestamp(end) - pd.DateOffset(years=years) - pd.Timedelta(days=7)).date()
    marks = ",".join("?" * len(isins))
    nav = pd.read_sql(
        f"SELECT isin, date, nav FROM nav WHERE date >= ? AND isin IN ({marks})",
        con,
        params=[str(start), *isins],
        parse_dates=["date"],
    )
    prices = nav.pivot(index="date", columns="isin", values="nav").resample("W-FRI").last()
    rets = np.log(prices).diff().iloc[1:]
    rets = rets[rets.notna().mean(axis=1) > 0.5]  # store-wide gaps
    rets = rets.loc[:, rets.isna().sum() <= 2]  # funds with their own gaps
    rets.index = rets.index.map(lambda d: min(d, pd.Timestamp(end)))  # last week ends at `end`
    return rets.fillna(0.0)


# GOAL:   a covariance matrix that is stable enough to optimise on.
# HOW:    Ledoit & Wolf (2004), "A well-conditioned estimator for large-dimensional covariance
#         matrices". With centred returns X (n weeks × p funds) and sample covariance S:
#           target F = μ·I, μ = average variance  (trace(S) / p)
#           δ² = ‖S − F‖² / p                       how far S is from the target
#           β² = Σ_k ‖x_k x_kᵀ − S‖² / (n² p)       how noisy S is (spread of one-week estimates)
#           shrinkage = min(β², δ²) / δ²            in [0, 1]
#           Σ = shrinkage·F + (1 − shrinkage)·S
#         (‖·‖ is the Frobenius norm.) Same formula as scikit-learn's LedoitWolf; the test
#         compares against numbers computed with it.
# RESULT: (covariance per period, shrinkage intensity).
def ledoit_wolf(returns: np.ndarray) -> tuple[np.ndarray, float]:
    x = returns - returns.mean(axis=0)
    n, p = x.shape
    s = x.T @ x / n
    mu = np.trace(s) / p
    target = mu * np.eye(p)
    delta2 = np.sum((s - target) ** 2) / p
    # Σ_k ‖x_k x_kᵀ − S‖² = Σ_k ‖x_k‖⁴ − n‖S‖²  (expands the square; avoids n p×p matrices)
    beta2 = (np.sum(np.sum(x**2, axis=1) ** 2) - n * np.sum(s**2)) / (n**2 * p)
    shrink = 0.0 if delta2 == 0 else min(beta2, delta2) / delta2
    return shrink * target + (1 - shrink) * s, float(shrink)


# GOAL:   weights where each fund contributes the same share of total risk.
# HOW:    risk contribution of fund i: RC_i = w_i (Σw)_i / σ(w), and Σ RC_i = σ(w).
#         Cyclical coordinate descent (Griveau-Billion, Richard & Roncalli, 2013): for each fund
#         in turn, solve the quadratic  Σ_ii w_i² + c_i w_i − b_i σ(w) = 0  for w_i (c_i = the
#         covariance with the other funds' current weights, b_i = 1/p), repeat until every
#         risk share is within tol of 1/p, then scale to sum to 1. Always converges for a
#         positive-definite Σ.
# RESULT: weights (sum 1, all > 0).
def risk_parity(cov: np.ndarray, tol: float = 1e-9, max_iter: int = 10_000) -> np.ndarray:
    p = len(cov)
    budget = np.full(p, 1.0 / p)
    w = 1 / np.sqrt(np.diag(cov))
    w /= w.sum()
    for _ in range(max_iter):
        for i in range(p):
            sigma = np.sqrt(w @ cov @ w)
            c = cov[i] @ w - cov[i, i] * w[i]
            w[i] = (-c + np.sqrt(c * c + 4 * cov[i, i] * budget[i] * sigma)) / (2 * cov[i, i])
        if np.max(np.abs(risk_contributions(w, cov) - budget)) < tol:
            break
    return w / w.sum()


def risk_contributions(w: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """Share of portfolio variance from each holding (sums to 1)."""
    return w * (cov @ w) / (w @ cov @ w)


def portfolio_vol(w: np.ndarray, cov: np.ndarray, periods: int = WEEKS_PER_YEAR) -> float:
    """Annualised volatility of a portfolio from a per-period covariance."""
    return float(np.sqrt(w @ cov @ w * periods))
