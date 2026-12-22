"""
Reason codes: every fact behind a profile and its portfolio, as data (P5-M5).

PLAN
  "Code decides, the LLM phrases" (lesson from P1). The explanation may only say what is here:
  each reason has an id and a dict of facts, numbers already in the unit the reader sees
  (percent, years). The template writer and the LLM both start from this list, and the
  faithfulness check (explain.py) accepts only numbers that appear in it.

  Reasons, in reading order:
    level        the risk level, its name, and which limit(s) set it
    follow_up    one per consistency check that fired (what was asked, how it was resolved)
    allocation   equity / bonds / money market shares and the level's equity band
    risk         expected and target volatility, and the data window
    funds        one per holding: name, block, weight, cost, rank in the cheapest-first list
    cost         the portfolio's yearly cost
    backtest     (optional) how today's portfolio behaved since 2020, with its caveat
    esg          (only if the user stated a preference) recorded but not applied, and why
    disclaimer   past ≠ future, not advice
  REQUIRED ids must be cited by every explanation.
"""

import re
from typing import Any

from portfolio_builder.portfolio import LEVELS, Portfolio
from portfolio_builder.scoring import Profile

REQUIRED = ("level", "allocation", "risk", "cost", "disclaimer")


def nice_name(policy_name: str) -> str:
    """Drop the legal suffix: 'BINDEX USA INDICE, FI COMPARTIMENTO 0' → 'BINDEX USA INDICE'.

    Umbrella sub-funds keep their own name ('DUX UMBRELLA, FI DUX UMBRELLA/EFIFUND RENTA
    VARIABLE GLOBAL' → 'DUX UMBRELLA/EFIFUND RENTA VARIABLE GLOBAL'). Upper case is kept, since
    title case garbles acronyms (BBVA, USA, ESG); digits are kept ('0-3') and allowed by the check.
    """
    m = re.match(
        r"^(.*?),?\s+F\.?I\.?(?=\s|$)(?:\s+COTIZADO)?(?:\s+ARMONIZADO)?\s*(.*)$", policy_name
    )
    if not m:
        return policy_name.strip()
    fund, rest = m.group(1).strip(" ,"), m.group(2).strip()
    return fund if rest in ("", "COMPARTIMENTO 0") else rest


def _pct(x: float, digits: int = 1) -> float:
    return round(100 * x, digits)


# GOAL:   the full list of reason codes for one result.
# HOW:    read the Profile, the Portfolio (and optionally its backtest dict) and copy the
#         numbers a reader needs, converted to percent and rounded the way they will be shown.
# RESULT: list of {"id": str, "facts": dict}. Ids repeat for follow_up and funds (one each).
def build_reasons(
    profile: Profile, portfolio: Portfolio, backtest: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    rule = LEVELS[portfolio.level]
    bw = portfolio.block_weights
    out: list[dict[str, Any]] = [
        {
            "id": "level",
            "facts": {
                "level": profile.level,
                "level_name": profile.level_name,
                "binding_limits": profile.binding,
                "limits": profile.limits,
            },
        }
    ]
    for f in profile.flags:
        out.append(
            {
                "id": "follow_up",
                "facts": {"check_id": f.id, "check": f.message, "resolution": f.resolution},
            }
        )
    out += [
        {
            "id": "allocation",
            "facts": {
                "equity_pct": _pct(bw["equity"], 0),
                "bond_pct": _pct(bw["bond"], 0),
                "money_market_pct": _pct(bw["money_market"], 0),
                "equity_band_min_pct": _pct(rule.equity[0], 0),
                "equity_band_max_pct": _pct(rule.equity[1], 0),
                "n_funds": len(portfolio.holdings),
            },
        },
        {
            "id": "risk",
            "facts": {
                "expected_volatility_pct": _pct(portfolio.expected_vol),
                "target_volatility_pct": _pct(portfolio.target_vol),
                "data_years": 3,
            },
        },
    ]
    for h in portfolio.holdings:
        out.append(
            {
                "id": "funds",
                "facts": {
                    "name": nice_name(h.name),
                    "block": h.block,
                    "weight_pct": _pct(h.weight),
                    "yearly_cost_pct": round(h.ter, 2),
                    "rank_cheapest": h.rank,
                    "eligible_funds": h.n_eligible,
                },
            }
        )
    out.append({"id": "cost", "facts": {"portfolio_yearly_cost_pct": round(portfolio.ter, 2)}})
    if backtest:
        out.append(
            {
                "id": "backtest",
                "facts": {
                    "from_year": int(backtest["start"][:4]),
                    "to_year": int(backtest["end"][:4]),
                    "return_per_year_pct": _pct(backtest["ret_ann"]),
                    "volatility_pct": _pct(backtest["vol_ann"]),
                    "worst_fall_pct": _pct(backtest["max_drawdown"]),
                    "caveat": "funds picked with today's data; not a track record",
                },
            }
        )
    if profile.esg_preference != "none":
        out.append(
            {
                "id": "esg",
                "facts": {
                    "preference": profile.esg_preference,
                    "applied": False,
                    "why": "the public fund data has no reliable sustainability flag per fund",
                },
            }
        )
    out.append(
        {
            "id": "disclaimer",
            "facts": {"past_is_not_future": True, "educational_not_advice": True},
        }
    )
    return out


def required_ids(reasons: list[dict[str, Any]]) -> set[str]:
    """Ids every explanation must cite: the fixed ones, plus esg when the user stated one."""
    present = {r["id"] for r in reasons}
    return set(REQUIRED) | ({"esg"} & present)
