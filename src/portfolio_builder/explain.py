"""
Explanations in plain words, checked against the reason codes (P5-M5).

PLAN
  1. check(): the faithfulness gate. An explanation is a list of paragraphs, each citing the
     reason ids it is based on. It passes only if
       - every number in the text appears in the reason codes (exactly, or rounded to a whole
         number or to one decimal), so the writer cannot invent or miscopy a figure;
       - every required reason is cited, and no cited id is made up;
       - the text is in the language that was asked for (English, Spanish or Catalan).
  2. template(): a writer made of fixed sentences per language, filled from the reason codes.
     Always available (CI, Docker, no Ollama), and it must pass check() itself (tested).
  3. explain(): with a chat function (local Ollama), ask the model to write from the reason
     codes, following a fixed paragraph plan; the disclaimer and the ESG note are always the
     fixed template wording, appended by code. Check; on failure retry once, telling it what was
     wrong; if it still fails, use the template and keep the problems in the result, so nothing
     unchecked ever reaches the user.
  LIMIT: check() proves every number EXISTS in the reason codes, not that it sits next to the
     right fact (a swapped volatility and cost would pass), and it does not catch claims without
     numbers ("guaranteed", "safe"). See README → Limitations.
"""

import json
import re
from collections.abc import Iterable
from typing import Any

from portfolio_builder.llm import ChatFn
from portfolio_builder.portfolio import Portfolio
from portfolio_builder.reasons import build_reasons, required_ids
from portfolio_builder.scoring import Profile

LANGUAGES = ("en", "es", "ca")
SCALE = (5,)  # "level 3 of 5": the scale is a fixed number every writer may use

# ---------------------------------------------------------------- the check

NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def _numbers_in(value: Any) -> Iterable[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        yield abs(float(value))
    elif isinstance(value, str):
        for m in NUMBER.finditer(value):
            yield float(m.group().replace(",", "."))
    elif isinstance(value, dict):
        for v in value.values():
            yield from _numbers_in(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _numbers_in(v)


def allowed_numbers(reasons: list[dict[str, Any]]) -> set[float]:
    """Every number a writer may use: the facts' values, digits inside names, and the scale."""
    allowed = {float(x) for x in SCALE}
    for r in reasons:
        for x in _numbers_in(r["facts"]):
            allowed |= {x, float(round(x)), round(x, 1)}
    return allowed


MARKERS = {
    "en": {"the", "and", "your", "is", "of", "with", "this", "year", "funds", "it", "are"},
    "es": {
        "el",
        "los",
        "las",
        "y",
        "tu",
        "su",
        "es",
        "con",
        "este",
        "esta",
        "año",
        "fondos",
        "son",
        "está",
        "más",
        "pero",
        "porque",
    },
    "ca": {
        "els",
        "les",
        "i",
        "teu",
        "teva",
        "és",
        "amb",
        "aquest",
        "aquesta",
        "any",
        "fons",
        "són",
        "està",
        "més",
        "però",
        "perquè",
    },
}


def detect_language(text: str) -> str:
    """Count marker words per language; the language with most wins ('unknown' on a tie)."""
    words = re.findall(r"[a-zàáèéíïòóúüñç·]+", text.lower())
    scores = {lang: sum(w in markers for w in words) for lang, markers in MARKERS.items()}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    return ranked[0][0] if ranked[0][1] > ranked[1][1] else "unknown"


# GOAL:   decide whether an explanation may be shown.
# HOW:    numbers (comma or point decimals) must be in allowed_numbers(); cited ids must cover
#         required_ids() and exist; detect_language() on the whole text must match.
# RESULT: list of problems in plain words; empty list = faithful.
def check(
    paragraphs: list[dict[str, Any]], reasons: list[dict[str, Any]], language: str
) -> list[str]:
    problems: list[str] = []
    allowed = allowed_numbers(reasons)
    text = "\n".join(p.get("text", "") for p in paragraphs)
    for m in NUMBER.finditer(text):
        x = float(m.group().replace(",", "."))
        if not any(abs(x - a) < 1e-6 for a in allowed):
            problems.append(f"number {m.group()} is not in the reason codes")
    cited = {i for p in paragraphs for i in p.get("reasons", [])}
    known = {r["id"] for r in reasons}
    for missing in sorted(required_ids(reasons) - cited):
        problems.append(f"reason '{missing}' is not cited")
    for unknown in sorted(cited - known):
        problems.append(f"reason '{unknown}' does not exist")
    found = detect_language(text)
    if found != language:
        problems.append(f"text looks like '{found}', expected '{language}'")
    return problems


# ---------------------------------------------------------------- the template writer

LEVEL_NAMES = {
    "en": {1: "Conservative", 2: "Moderate", 3: "Balanced", 4: "Dynamic", 5: "Aggressive"},
    "es": {1: "Conservador", 2: "Moderado", 3: "Equilibrado", 4: "Dinámico", 5: "Agresivo"},
    "ca": {1: "Conservador", 2: "Moderat", 3: "Equilibrat", 4: "Dinàmic", 5: "Agressiu"},
}
LIMITS = {
    "en": {
        "tolerance": "risk tolerance",
        "capacity": "capacity for loss",
        "horizon": "time horizon",
        "knowledge": "knowledge and experience",
    },
    "es": {
        "tolerance": "tolerancia al riesgo",
        "capacity": "capacidad para asumir pérdidas",
        "horizon": "horizonte temporal",
        "knowledge": "conocimientos y experiencia",
    },
    "ca": {
        "tolerance": "tolerància al risc",
        "capacity": "capacitat per assumir pèrdues",
        "horizon": "horitzó temporal",
        "knowledge": "coneixements i experiència",
    },
}
BLOCKS = {
    "en": {"equity": "equity", "bond": "bonds", "money_market": "money market"},
    "es": {"equity": "renta variable", "bond": "renta fija", "money_market": "monetario"},
    "ca": {"equity": "renda variable", "bond": "renda fixa", "money_market": "monetari"},
}
CHECKS = {
    "en": {
        "X1": "you need the money within 2 years but chose high-risk answers",
        "X2": "you have little investment experience but chose high-risk answers",
        "X3": "this is emergency money but you gave a long horizon",
        "X4": "two of your answers about losses disagreed",
        "X5": "you have little savings left after investing",
    },
    "es": {
        "X1": "necesitas el dinero en menos de 2 años pero elegiste respuestas de alto riesgo",
        "X2": "tienes poca experiencia inversora pero elegiste respuestas de alto riesgo",
        "X3": "es tu dinero de emergencia pero indicaste un horizonte largo",
        "X4": "dos de tus respuestas sobre pérdidas no coincidían",
        "X5": "te quedan pocos ahorros después de invertir",
    },
    "ca": {
        "X1": "necessites els diners en menys de 2 anys però vas triar respostes d'alt risc",
        "X2": "tens poca experiència inversora però vas triar respostes d'alt risc",
        "X3": "són els teus diners d'emergència però vas indicar un horitzó llarg",
        "X4": "dues de les teves respostes sobre pèrdues no coincidien",
        "X5": "et queden pocs estalvis després d'invertir",
    },
}
RESOLUTION = {
    "en": {
        "made_prudent": "so the more prudent reading applies.",
        "confirmed": "and you confirmed your answer.",
        "warning": "so please keep this in mind.",
        "pending": "and until you answer the follow-up question, the prudent reading applies.",
    },
    "es": {
        "made_prudent": "así que se aplica la lectura más prudente.",
        "confirmed": "y confirmaste tu respuesta.",
        "warning": "así que tenlo en cuenta.",
        "pending": "y hasta que respondas la pregunta de control, se aplica la lectura prudente.",
    },
    "ca": {
        "made_prudent": "així que s'aplica la lectura més prudent.",
        "confirmed": "i vas confirmar la teva resposta.",
        "warning": "així que tingues-ho en compte.",
        "pending": "i fins que responguis la pregunta de control, s'aplica la lectura prudent.",
    },
}
T = {
    "en": {
        "level": "Your risk level is {level} of 5 ({name}). Your answers set a limit for each "
        "area, and the level is the lowest of them. {binding}",
        "binding_one": "The limit that decided it is your {limits}.",
        "binding_many": "These limits decided it together: {limits}.",
        "follow_up": "One check was raised because {check}, {resolution}",
        "allocation": "The portfolio holds {equity} equity, {bond} bonds and {money} money market. "
        "For this level, equity may range from {lo} to {hi}.",
        "risk": "Over the last {years} years, a portfolio like this moved about {vol} a year, "
        "against a target of {target} for this level.",
        "funds_intro": "It holds {n} funds, picked by rules: lowest cost first, no entry or exit "
        "fees, and no two funds that move almost the same way.",
        "fund": "{name} ({block}): {weight} of the portfolio, yearly cost {cost}.",
        "cost": "The total yearly cost of the portfolio is {cost}.",
        "backtest": "Replayed from {y0} to {y1}, it returned {ret} a year with a worst fall of "
        "{dd}. The funds were picked with today's data, so this is not a track record.",
        "esg": "You told us sustainability matters to you. The public fund data has no reliable "
        "sustainability label per fund, so this portfolio could not take it into account.",
        "disclaimer": "Past behaviour is not a guide to future results. This is an educational "
        "demo, not investment advice.",
    },
    "es": {
        "level": "Tu nivel de riesgo es {level} de 5 ({name}). Tus respuestas fijan un límite "
        "para cada área, y el nivel es el más bajo de ellos. {binding}",
        "binding_one": "El límite que lo ha decidido es este: {limits}.",
        "binding_many": "Estos límites lo han decidido juntos: {limits}.",
        "follow_up": "Se activó una comprobación porque {check}, {resolution}",
        "allocation": "La cartera tiene un {equity} en renta variable, un {bond} en renta fija y "
        "un {money} en monetario. Para este nivel, la renta variable puede ir del "
        "{lo} al {hi}.",
        "risk": "En los últimos {years} años, una cartera como esta se movió alrededor de un {vol} "
        "al año, con un objetivo del {target} para este nivel.",
        "funds_intro": "Tiene {n} fondos, elegidos con reglas: primero los más baratos, sin "
        "comisiones de entrada ni de salida, y sin dos fondos que se muevan casi "
        "igual.",
        "fund": "{name} ({block}): {weight} de la cartera, coste anual {cost}.",
        "cost": "El coste anual total de la cartera es del {cost}.",
        "backtest": "Reproducida de {y0} a {y1}, rindió un {ret} al año con una caída máxima del "
        "{dd}. Los fondos se eligieron con datos de hoy, así que esto no es un "
        "historial real.",
        "esg": "Nos dijiste que la sostenibilidad te importa. Los datos públicos de fondos no "
        "tienen una etiqueta fiable de sostenibilidad por fondo, así que esta cartera no "
        "ha podido tenerla en cuenta.",
        "disclaimer": "El comportamiento pasado no garantiza resultados futuros. Esto es una "
        "demo educativa, no asesoramiento de inversión.",
    },
    "ca": {
        "level": "El teu nivell de risc és {level} de 5 ({name}). Les teves respostes fixen un "
        "límit per a cada àrea, i el nivell és el més baix de tots. {binding}",
        "binding_one": "El límit que l'ha decidit és aquest: {limits}.",
        "binding_many": "Aquests límits l'han decidit junts: {limits}.",
        "follow_up": "Es va activar una comprovació perquè {check}, {resolution}",
        "allocation": "La cartera té un {equity} en renda variable, un {bond} en renda fixa i un "
        "{money} en monetari. Per a aquest nivell, la renda variable pot anar del "
        "{lo} al {hi}.",
        "risk": "Els últims {years} anys, una cartera com aquesta es va moure al voltant d'un "
        "{vol} l'any, amb un objectiu del {target} per a aquest nivell.",
        "funds_intro": "Té {n} fons, triats amb regles: primer els més barats, sense comissions "
        "d'entrada ni de sortida, i sense dos fons que es moguin gairebé igual.",
        "fund": "{name} ({block}): {weight} de la cartera, cost anual {cost}.",
        "cost": "El cost anual total de la cartera és del {cost}.",
        "backtest": "Reproduïda de {y0} a {y1}, va rendir un {ret} l'any amb una caiguda màxima "
        "del {dd}. Els fons es van triar amb dades d'avui, així que això no és un "
        "historial real.",
        "esg": "Ens vas dir que la sostenibilitat t'importa. Les dades públiques de fons no "
        "tenen una etiqueta fiable de sostenibilitat per fons, així que aquesta cartera no "
        "l'ha pogut tenir en compte.",
        "disclaimer": "El comportament passat no garanteix resultats futurs. Això és una demo "
        "educativa, no assessorament d'inversió.",
    },
}
AND = {"en": " and ", "es": " y ", "ca": " i "}


def fmt_pct(x: float, language: str) -> str:
    """46.0 → '46%' (en) / '46 %' (es, ca, no-break space); 6.05 → '6.05%' / '6,05 %'."""
    s = f"{x:.0f}" if abs(x - round(x)) < 1e-9 else f"{x:.2f}".rstrip("0").rstrip(".")
    # es/ca put a space before %; a no-break space keeps "0,1 %" on one line
    return f"{s}%" if language == "en" else f"{s.replace('.', ',')}\u00a0%"


# GOAL:   a faithful explanation without any model.
# HOW:    one paragraph per reason group, sentences from T[language] filled with the facts.
# RESULT: list of {"reasons": [...], "text": str}.
def template(reasons: list[dict[str, Any]], language: str) -> list[dict[str, Any]]:
    t, pct = T[language], (lambda x: fmt_pct(x, language))
    by_id: dict[str, list[dict[str, Any]]] = {}
    for r in reasons:
        by_id.setdefault(r["id"], []).append(r["facts"])
    lv = by_id["level"][0]
    names = [LIMITS[language][b] for b in lv["binding_limits"]]
    limits = names[0] if len(names) == 1 else ", ".join(names[:-1]) + AND[language] + names[-1]
    binding = t["binding_one" if len(names) == 1 else "binding_many"].format(limits=limits)
    out = [
        {
            "reasons": ["level"],
            "text": t["level"].format(
                level=lv["level"], name=LEVEL_NAMES[language][lv["level"]], binding=binding
            ),
        }
    ]
    for f in by_id.get("follow_up", []):
        text = t["follow_up"].format(
            check=CHECKS[language].get(f["check_id"], f["check"]),
            resolution=RESOLUTION[language].get(f["resolution"], ""),
        )
        out.append({"reasons": ["follow_up"], "text": text})
    a, r = by_id["allocation"][0], by_id["risk"][0]
    out.append(
        {
            "reasons": ["allocation", "risk"],
            "text": t["allocation"].format(
                equity=pct(a["equity_pct"]),
                bond=pct(a["bond_pct"]),
                money=pct(a["money_market_pct"]),
                lo=pct(a["equity_band_min_pct"]),
                hi=pct(a["equity_band_max_pct"]),
            )
            + " "
            + t["risk"].format(
                years=r["data_years"],
                vol=pct(r["expected_volatility_pct"]),
                target=pct(r["target_volatility_pct"]),
            ),
        }
    )
    funds = [
        t["fund"].format(
            name=f["name"],
            block=BLOCKS[language][f["block"]],
            weight=pct(f["weight_pct"]),
            cost=pct(f["yearly_cost_pct"]),
        )
        for f in by_id.get("funds", [])
    ]
    cost = t["cost"].format(cost=pct(by_id["cost"][0]["portfolio_yearly_cost_pct"]))
    out.append(
        {
            "reasons": ["funds", "cost"],
            "text": " ".join([t["funds_intro"].format(n=a["n_funds"]), *funds, cost]),
        }
    )
    if "backtest" in by_id:
        b = by_id["backtest"][0]
        out.append(
            {
                "reasons": ["backtest"],
                "text": t["backtest"].format(
                    y0=b["from_year"],
                    y1=b["to_year"],
                    ret=pct(b["return_per_year_pct"]),
                    dd=pct(abs(b["worst_fall_pct"])),
                ),
            }
        )
    if "esg" in by_id:
        out.append({"reasons": ["esg"], "text": t["esg"]})
    out.append({"reasons": ["disclaimer"], "text": t["disclaimer"]})
    return out


# ---------------------------------------------------------------- the LLM writer

LANGUAGE_NAMES = {"en": "English", "es": "Spanish", "ca": "Catalan"}
SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "paragraphs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "reasons": {"type": "array", "items": {"type": "string"}},
                    "text": {"type": "string"},
                },
                "required": ["reasons", "text"],
            },
        }
    },
    "required": ["paragraphs"],
}
SYSTEM = """You explain an investment profile and a model portfolio to a private investor.
Write in {language_name}, in short plain sentences, second person, friendly and neutral.
Use ONLY the facts in the reason codes you are given. Rules:
- Every number you write must appear in the reason codes (you may round to a whole number).
  Write numbers as digits. Do not compute new numbers (no sums, differences or averages).
- Do not add advice, predictions or facts that are not in the reason codes.
- Each paragraph lists the ids of the reason codes it uses in "reasons".
- Write exactly these paragraphs, in this order, citing these ids:
{plan}
- Do not write a disclaimer or a note on sustainability: fixed wording is added after your text.
- Translate field values (level names, limits, asset classes) into {language_name};
  keep fund names exactly as given.
Reply with JSON: {{"paragraphs": [{{"reasons": ["level"], "text": "..."}}, ...]}}"""

# Fixed wording, never left to the model (eval 2026-12-22: the disclaimer was the reason most
# often missing, 19 of 43 problems). Compliance text should not be paraphrased anyway.
FIXED_IDS = ("esg", "disclaimer")


def _plan(reasons: list[dict[str, Any]]) -> str:
    ids = {r["id"] for r in reasons}
    steps = [
        ["level"] + (["follow_up"] if "follow_up" in ids else []),
        ["allocation", "risk"],
        ["funds", "cost"],
    ] + ([["backtest"]] if "backtest" in ids else [])
    return "\n".join(f"  {i}. {json.dumps(step)}" for i, step in enumerate(steps, 1))


def _llm(chat: ChatFn, reasons: list[dict[str, Any]], language: str, problems: list[str]) -> list:
    system = SYSTEM.format(language_name=LANGUAGE_NAMES[language], plan=_plan(reasons))
    user = "Reason codes:\n" + json.dumps(reasons, ensure_ascii=False, indent=1)
    if problems:
        user += (
            "\n\nYour previous explanation was rejected: "
            + "; ".join(problems)
            + ". Write it again and fix these problems."
        )
    reply = chat(system, user, SCHEMA)
    paragraphs = reply.get("paragraphs", []) if isinstance(reply, dict) else []
    # keep the model's paragraphs except any it wrote for the fixed ids, then add the fixed ones
    own = [
        p
        for p in paragraphs
        if isinstance(p, dict) and not set(p.get("reasons", [])) <= set(FIXED_IDS)
    ]
    fixed = [p for p in template(reasons, language) if set(p["reasons"]) <= set(FIXED_IDS)]
    return own + fixed if own else []


# GOAL:   the explanation shown to the user, always faithful.
# HOW:    build the reason codes; without a chat function → template. With one → model, check,
#         one retry with the problems, then template as the fallback. A model error (Ollama not
#         running) also falls back, and is reported.
# RESULT: {"language", "writer", "attempts", "problems", "paragraphs", "reasons"}.
def explain(
    profile: Profile,
    portfolio: Portfolio,
    language: str = "en",
    chat: ChatFn | None = None,
    backtest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if language not in LANGUAGES:
        raise ValueError(f"language must be one of {LANGUAGES}")
    reasons = build_reasons(profile, portfolio, backtest)
    result: dict[str, Any] = {"language": language, "reasons": reasons, "problems": []}
    if chat is not None:
        problems: list[str] = []
        attempts = 0
        for attempt in (1, 2):
            attempts = attempt
            try:
                paragraphs = _llm(chat, reasons, language, problems)
            except RuntimeError as e:
                result["problems"] = [f"model unavailable: {e}"]
                break
            problems = check(paragraphs, reasons, language) if paragraphs else ["empty reply"]
            if not problems:
                return {**result, "writer": "llm", "attempts": attempt, "paragraphs": paragraphs}
            result["problems"] = problems
        result["writer"] = "template (model rejected)"
        result["attempts"] = attempts
    else:
        result["writer"] = "template"
        result["attempts"] = 0
    result["paragraphs"] = template(reasons, language)
    return result
