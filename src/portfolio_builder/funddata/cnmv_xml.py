"""
Parsers for the CNMV "Descarga de información individual" XML files (P5-M2).

PLAN
  The CNMV publishes one zip per month. Every zip has FONDREGISTRO (who is who) and FONDMENS
  (daily prices); the June and December zips also have FONDTRIM (category, fees, TER, quarterly
  returns and volatility). All three share one hierarchy:

      Entidad (fund: Tipo + NumeroRegistro)
        └─ Compartimento (sub-fund: NumeroCompartimento)   ← the investment policy lives here
             └─ Clase (share class: NumeroClase + ISIN)     ← prices and fees live here

  Each parser turns one XML file (bytes) into plain dicts, one per share class (or per fund for
  the registry), with no database code, so they are easy to test with tiny fixture files.
  Field meanings come from the CNMV "Documento Explicativo" PDFs shipped inside each zip.
"""

import datetime as dt
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any


# GOAL:   read numbers and texts safely (fields can be missing or blank).
# HOW:    findtext + strip; empty → None; numbers parsed as float.
# RESULT: helpers used by every parser below.
def _text(el: ET.Element, path: str) -> str | None:
    v = el.findtext(path)
    v = v.strip() if v is not None else None
    return v or None


def _num(el: ET.Element, path: str) -> float | None:
    v = _text(el, path)
    return float(v) if v is not None else None


def period_of(root: ET.Element) -> str:
    """FechaDatos is 'YYYYMM' (the month the file describes)."""
    return root.findtext("FechaDatos").strip()


def fund_id(entity: ET.Element) -> str:
    # Tipo + NumeroRegistro together identify a fund (a SICAV can share the number, see PDF).
    return f"{_text(entity, 'Tipo')}-{_text(entity, 'NumeroRegistro')}"


# GOAL:   who is who: fund, sub-funds, classes, manager and its banking group.
# HOW:    one dict per fund with nested sub-funds and classes (ISIN per class).
# RESULT: [{"fund_id", "name", "etf", "manager", "manager_group", "depositary",
#           "subfunds": [{"compartment", "name", "classes": [{"class_no", "class_name", "isin"}]}]}]
def parse_registro(xml: bytes) -> tuple[str, list[dict[str, Any]]]:
    root = ET.fromstring(xml)
    funds = []
    for e in root.findall("Entidad"):
        funds.append(
            {
                "fund_id": fund_id(e),
                "name": _text(e, "Denominacion"),
                "etf": (_text(e, "ETF") or "NO").upper().startswith("S"),
                "manager": _text(e, "Gestora/DenominacionGestora"),
                "manager_group": _text(e, "Gestora/GrupoGestora/DenominacionGrupoGestora"),
                "depositary": _text(e, "Depositario/DenominacionDepositario"),
                "subfunds": [
                    {
                        "compartment": int(_text(c, "NumeroCompartimento")),
                        "name": _text(c, "DenominacionCompartimento"),
                        "classes": [
                            {
                                "class_no": int(_text(k, "NumeroClase")),
                                "class_name": _text(k, "DenominacionClase"),
                                "isin": _text(k, "ISIN"),
                            }
                            for k in c.findall("Clase")
                        ],
                    }
                    for c in e.findall("Compartimento")
                ],
            }
        )
    return period_of(root), funds


# GOAL:   daily prices for every share class in one month.
# HOW:    VLDiario holds VL_Dia1..VL_Dia31; the day number + FechaDatos give the date. Days that
#         don't exist (30 Feb) or are blank are skipped. AuM and unitholders: we keep the LAST
#         value of the month only (enough for size filters, and 30× less data).
# RESULT: per class {"isin", "navs": [(date, nav)], "aum", "holders"} (month-end values).
def parse_mens(xml: bytes) -> tuple[str, Iterator[dict[str, Any]]]:
    root = ET.fromstring(xml)
    period = period_of(root)
    year, month = int(period[:4]), int(period[4:])

    def last_value(el: ET.Element | None, prefix: str) -> float | None:
        if el is None:
            return None
        for day in range(31, 0, -1):
            v = _num(el, f"{prefix}_Dia{day}")
            if v is not None:
                return v
        return None

    def rows() -> Iterator[dict[str, Any]]:
        for e in root.findall("Entidad"):
            for c in e.findall("Compartimento"):
                for k in c.findall("Clase"):
                    navs = []
                    vl = k.find("VLDiario")
                    for day in range(1, 32):
                        v = _num(vl, f"VL_Dia{day}") if vl is not None else None
                        if v is None or v <= 0:
                            continue
                        try:
                            navs.append((dt.date(year, month, day), v))
                        except ValueError:  # e.g. 31 April
                            continue
                    holders = last_value(k.find("ParticipesDiario"), "Participes")
                    yield {
                        "fund_id": fund_id(e),
                        "compartment": int(_text(c, "NumeroCompartimento")),
                        "isin": _text(k, "ISIN"),
                        "navs": navs,
                        "aum": last_value(k.find("PatrimonioDiario"), "Patrimonio"),
                        "holders": int(holders) if holders is not None else None,
                    }

    return period, rows()


# GOAL:   the facts we rank and filter funds by: official category, fees, TER, returns, volatility.
# HOW:    VocacionInversora and ClaseFondo are per sub-fund; the rest per class. "TrimestreActual"
#         is the quarter ending at FechaDatos, T_1..T_3 the three before it. Percentages as given.
#         Units (FONDTRIM Documento Explicativo): fees are what was ACCRUED in the period, and the
#         period is a semester in the June/December files → *_period fields. TER is given per
#         quarter (not annualised) → ter_12m = sum of the last four quarters (None if one missing).
# RESULT: per class dict ready for the class_facts table (plus sub-fund category fields).
def parse_trim(xml: bytes) -> tuple[str, list[dict[str, Any]]]:
    root = ET.fromstring(xml)
    out = []
    for e in root.findall("Entidad"):
        for c in e.findall("Compartimento"):
            category = _text(c, "VocacionInversora")
            fund_type = _text(c, "ClaseFondo")
            for k in c.findall("Clase"):
                row = {
                    "fund_id": fund_id(e),
                    "compartment": int(_text(c, "NumeroCompartimento")),
                    "category": category,
                    "fund_type": fund_type,
                    "isin": _text(k, "ISIN"),
                    "currency": _text(k, "CodigoDivisa"),
                    "aum": _num(k, "Patrimonio"),
                    "holders": _num(k, "NumeroParticipes"),
                    "mgmt_fee_period": _num(k, "ComisionGestion"),
                    "mgmt_fee_base": _text(k, "BaseCalculo_ComisionGestion"),
                    "depositary_fee_period": _num(k, "ComisionDepositario"),
                    "entry_fee_max": _num(k, "ComisionSuscripcionMaxima"),
                    "exit_fee_max": _num(k, "ComisionReembolsoMaxima"),
                }
                for i, tag in enumerate(("TrimestreActual", "T_1", "T_2", "T_3")):
                    row[f"ret_q{i}"] = _num(k, f"Rentabilidad/Rentabilidad_{tag}")
                    row[f"vol_q{i}"] = _num(k, f"Volatilidad_VL/Volatilidad_{tag}")
                    row[f"ter_q{i}"] = _num(k, f"RatioTotalGastos/RatioTotalGastos_{tag}")
                quarters = [row[f"ter_q{i}"] for i in range(4)]
                row["ter_12m"] = (
                    round(sum(quarters), 4) if all(q is not None for q in quarters) else None
                )
                out.append(row)
    return period_of(root), out
