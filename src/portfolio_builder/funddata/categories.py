"""
Asset classes from CNMV categories (P5-M2 slice 2).

PLAN
  1. The CNMV gives each sub-fund a "vocación inversora" (13 labels, e.g. "Renta Fija Euro").
     Portfolio construction needs fewer, coarser buckets, so we map each label to an ASSET CLASS.
  2. ~180 live sub-funds have no label: money-market and short-term bond funds, index trackers and
     target-maturity funds (checked by hand on the real store, 2026-12-16). For those we infer the
     class from the fund name (keywords), and if the name says nothing, from volatility.
  3. Two data-quality guards, found on the real store (2026-12-16):
     - Umbrella funds: the CNMV file repeats ONE label for every sub-fund of an umbrella
       (e.g. an umbrella's equity and short-term bond sub-funds both say "Renta Variable
       Internacional"). When all sub-funds of a multi-sub-fund umbrella share a label, the caller
       passes trust_label=False and we use the name, then volatility.
     - Label vs behaviour: if the label's class is 3+ steps away from what the volatility says
       (a "bond" fund moving 19 % a year), we trust the prices. It was 2+ steps until M5
       (2026-12-22): that relabelled 36 funds that were fine, e.g. dollar bond funds (7–8 % a
       year from the currency), a 7–10-year government bond fund, and cautious mixed funds
       turned into "bond" although they hold equity. Spotted by the P2 fund-catalogue project.
  4. Every result says where it came from (cnmv / name / volatility), so the README can report how
     many funds were classified by each route and a wrong rule is easy to trace.
"""

import re
import unicodedata

# Asset classes used by the portfolio builder (M4 bands are defined on these).
MONEY = "money_market"  # money market and very short-term bonds
BOND = "bond"
MIXED_BOND = "mixed_bond"  # mostly bonds, some equity
MIXED_EQUITY = "mixed_equity"  # mostly equity, some bonds
EQUITY = "equity"
GLOBAL = "global"  # CNMV "Global": flexible, no fixed mix → split by volatility below
ABSOLUTE = "absolute_return"
GUARANTEED = "guaranteed"  # closed to new money most of the time → excluded from portfolios
TARGET = "target_maturity"  # buy-and-hold until a date → excluded from portfolios

CNMV_MAP = {
    "renta fija euro": BOND,
    "renta fija internacional": BOND,
    "renta fija mixta euro": MIXED_BOND,
    "renta fija mixta internacional": MIXED_BOND,
    "renta variable mixta euro": MIXED_EQUITY,
    "renta variable mixta internacional": MIXED_EQUITY,
    "renta variable euro": EQUITY,
    "renta variable internacional": EQUITY,
    "global": GLOBAL,
    "retorno absoluto": ABSOLUTE,
    "garantizado de rendimiento fijo": GUARANTEED,
    "garantizado de rendimiento variable": GUARANTEED,
    "de garantia parcial": GUARANTEED,
    "iic de gestion pasiva": None,  # passive = any asset → decide by name/volatility
    "monetario": MONEY,
    "monetario a corto plazo": MONEY,
    "renta fija euro corto plazo": MONEY,
}

# Name rules, checked in order (first match wins). Names are upper-case, accents removed.
NAME_RULES = [
    (r"\bOBJETIVO\b|\bHORIZONTE\b|\bVENCIMIENTO\b|\b20[2-4]\d\b", TARGET),
    (
        r"MONETARI|\bDINERO\b|TESORERIA|LIQUIDEZ|FONDEPOSITO|FONDCUENTA|\bTRANSITO\b|6 MESES"
        r"|CORTO PLAZO|\bCORTO\b|\bAHORRO\b|RENDIMIENTO\b",
        MONEY,
    ),
    (
        r"\bBOLSA\b|ACCIONES|RENTA VARIABLE|EQUITY|IBEX|STOXX|S&P|STANDARD & POOR|NASDAQ|MSCI"
        r"|INDICE (ESPANA|EURO|USA|JAPON)",
        EQUITY,
    ),
    (r"RENTA FIJA|\bDEUDA\b|BONOS|\bBOND|CORPORATIV|\bCREDITO\b", BOND),
]


def fix_label(label: object) -> str | None:
    """Repair the one garbled CNMV label seen so far: "Garantáa" → "Garantía"."""
    if not isinstance(label, str):  # None, or NaN coming from pandas
        return None
    return label.replace("Garantáa", "Garantía").strip()


def _plain(text: str) -> str:
    # GOAL: compare names without accents/case. HOW: Unicode NFKD, drop combining marks, upper-case.
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).upper()


# GOAL:   bucket a fund by how much its price moves when nothing else is known.
# HOW:    thresholds on annualised volatility (%), roughly the PRIIPs MRM bands (see metrics.py).
# RESULT: one of the asset classes above.
def class_from_volatility(vol_pct: float) -> str:
    if vol_pct < 1.0:
        return MONEY
    if vol_pct < 4.0:
        return BOND
    if vol_pct < 7.0:
        return MIXED_BOND
    if vol_pct < 11.0:
        return MIXED_EQUITY
    return EQUITY


LADDER = [MONEY, BOND, MIXED_BOND, MIXED_EQUITY, EQUITY]  # ordered by typical volatility

# A year in the name (2020–2049) marks a dated fund: target maturity ("RENTA FIJA 2027"),
# lifecycle glide path ("DESTINO 2040") or guaranteed. Found in M4 (2026-12-22): 43 of them had a
# plain "Renta Fija Euro" label and were in the universe. They are buy-and-hold until the date or
# change mix every year, so they never fit a model portfolio; the year beats the label.
DATED = r"\b20[2-4]\d\b"


# GOAL:   one asset class per sub-fund, with its source.
# HOW:    a year in the name → dated fund (target maturity), whatever the label says unless it
#         is "guaranteed"; then CNMV label → map; missing/passive → name rules → volatility.
#         "Global" is split by volatility too, because CNMV "Global" funds range from cautious
#         to all-equity.
# RESULT: (asset_class, source) with source in {"name (dated fund)", "cnmv", "cnmv+volatility",
#         "name", "volatility", "volatility (label inconsistent)"}.
def asset_class(
    category: str | None, fund_name: str, vol_pct: float | None, trust_label: bool = True
) -> tuple[str, str]:
    label = fix_label(category) if trust_label else None
    key = _plain(label).lower() if label else None
    mapped = CNMV_MAP.get(key) if key else None
    if mapped != GUARANTEED and re.search(DATED, _plain(fund_name or "")):
        return TARGET, "name (dated fund)"
    if mapped == GLOBAL:
        if vol_pct is None:
            return GLOBAL, "cnmv"
        return class_from_volatility(vol_pct), "cnmv+volatility"
    if mapped is not None:
        if vol_pct is not None and mapped in LADDER:
            by_vol = class_from_volatility(vol_pct)
            if abs(LADDER.index(mapped) - LADDER.index(by_vol)) >= 3:
                return by_vol, "volatility (label inconsistent)"
        return mapped, "cnmv"
    name = _plain(fund_name or "")
    for pattern, cls in NAME_RULES:
        if re.search(pattern, name):
            return cls, "name"
    if vol_pct is not None:
        return class_from_volatility(vol_pct), "volatility"
    return GLOBAL, "unknown"
