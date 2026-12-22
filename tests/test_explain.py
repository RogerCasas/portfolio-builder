"""
Tests for reason codes, the faithfulness check and both writers (P5-M5).

GOAL:   nothing unchecked can reach the user: the template always passes the check, the check
        catches invented numbers, missing reasons and the wrong language, and a model that keeps
        failing (or is not running) falls back to the template.
HOW:    portfolios from the synthetic market of test_portfolio; fake chat functions instead of
        Ollama (CI has no model).
RESULT: pytest passes without Ollama.
"""

import copy

import pytest
from test_scoring import middle

from portfolio_builder import explain as ex
from portfolio_builder import portfolio as pf
from portfolio_builder.demo import demo_market as synthetic_market
from portfolio_builder.reasons import build_reasons, nice_name, required_ids
from portfolio_builder.scoring import score

MARKET = synthetic_market()

ANSWERS = {  # answers → levels 1..5 (checked in test_answers_cover_every_level)
    1: {**middle(), "Q1": "a", "Q2": "a", "Q10": "a", "Q11": "a", "Q12": "a", "Q13": "a"},
    2: {**middle(), "Q1": "b"},
    3: middle(),
    4: {q: "d" for q in middle()} | {"Q7": "c", "Q8": "c", "Q14": "a"},
    5: {q: "e" for q in middle()} | {"Q7": "d", "Q8": "d", "Q14": "a"},
}


def built(level: int, **changes):
    prof = score({**ANSWERS[level], **changes})
    return prof, pf.build(prof.level, *MARKET, esg_preference=prof.esg_preference)


def test_answers_cover_every_level():
    assert [score(a).level for a in ANSWERS.values()] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("language", ex.LANGUAGES)
@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_template_always_passes_the_check(level, language):
    prof, p = built(level, Q14="c")  # with an ESG preference, so the esg reason is required
    reasons = build_reasons(
        prof,
        p,
        backtest={
            "start": "2020-02-03",
            "end": "2026-08-31",
            "ret_ann": 0.068,
            "vol_ann": 0.07,
            "max_drawdown": -0.162,
        },
    )
    paragraphs = ex.template(reasons, language)
    assert ex.check(paragraphs, reasons, language) == []
    assert "esg" in required_ids(reasons)


def test_template_with_a_follow_up_flag():
    a = {**middle(), "Q1": "a", "Q10": "e", "Q11": "e", "Q12": "e", "Q13": "e"}
    prof = score(a, {"X1": "a"})
    p = pf.build(prof.level, *MARKET)
    out = ex.explain(prof, p, "ca")
    assert out["writer"] == "template" and ex.check(out["paragraphs"], out["reasons"], "ca") == []
    assert any("follow_up" in par["reasons"] for par in out["paragraphs"])


@pytest.fixture
def case():
    prof, p = built(3)
    reasons = build_reasons(prof, p)
    return reasons, ex.template(reasons, "en")


def test_check_catches_an_invented_number(case):
    reasons, paragraphs = case
    bad = copy.deepcopy(paragraphs)
    bad[0]["text"] += " Expect 7.3% a year."
    assert ex.check(bad, reasons, "en") == ["number 7.3 is not in the reason codes"]


def test_check_accepts_rounding_and_comma_decimals(case):
    reasons, paragraphs = case
    vol = next(r for r in reasons if r["id"] == "risk")["facts"]["expected_volatility_pct"]
    ok = copy.deepcopy(paragraphs)
    ok[0]["text"] += f" It moves about {round(vol)}% or {vol:.1f}% a year."
    assert ex.check(ok, reasons, "en") == []
    es = ex.template(reasons, "es")
    assert any("," in p["text"] for p in es) and ex.check(es, reasons, "es") == []


def test_check_catches_missing_and_unknown_reasons(case):
    reasons, paragraphs = case
    bad = [p for p in paragraphs if "disclaimer" not in p["reasons"]]
    bad.append({"reasons": ["guarantee"], "text": "The fund is safe and the cost is low."})
    problems = ex.check(bad, reasons, "en")
    assert "reason 'disclaimer' is not cited" in problems
    assert "reason 'guarantee' does not exist" in problems


def test_check_catches_the_wrong_language(case):
    reasons, _ = case
    spanish = ex.template(reasons, "es")
    assert ex.check(spanish, reasons, "ca") == ["text looks like 'es', expected 'ca'"]


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Your portfolio is balanced and the cost is low.", "en"),
        ("Tu cartera está equilibrada y el coste es bajo.", "es"),
        ("La teva cartera està equilibrada i el cost és baix.", "ca"),
    ],
)
def test_detect_language(text, language):
    assert ex.detect_language(text) == language


def test_fmt_pct():
    assert ex.fmt_pct(46.0, "en") == "46%"
    assert ex.fmt_pct(6.05, "es") == "6,05\u00a0%"
    assert ex.fmt_pct(0.2, "ca") == "0,2\u00a0%"


def test_nice_name():
    assert nice_name("BINDEX USA INDICE, FI COMPARTIMENTO 0") == "BINDEX USA INDICE"
    assert nice_name("ACCION EUROSTOXX 50 ETF, FI COTIZADO ARMONIZADO COMPARTIMENTO 0") == (
        "ACCION EUROSTOXX 50 ETF"
    )
    assert nice_name("X RF PRIVADA 2027, F.I. COMPARTIMENTO 0") == "X RF PRIVADA 2027"
    assert nice_name("DUX UMBRELLA, FI DUX UMBRELLA/EFIFUND RV GLOBAL") == (
        "DUX UMBRELLA/EFIFUND RV GLOBAL"
    )


# ---------------------------------------------------------------- the model path (fake chat)


def fake_chat(replies):
    calls = []

    def chat(system, user, schema):
        calls.append(user)
        reply = replies[min(len(calls), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    chat.calls = calls
    return chat


def test_model_reply_that_passes_is_used():
    prof, p = built(3)
    good = {"paragraphs": ex.template(build_reasons(prof, p), "en")}
    out = ex.explain(prof, p, "en", chat=fake_chat([good]))
    assert (out["writer"], out["attempts"], out["problems"]) == ("llm", 1, [])


def test_model_gets_one_retry_with_its_problems():
    prof, p = built(3)
    good = ex.template(build_reasons(prof, p), "en")
    bad = copy.deepcopy(good)
    bad[0]["text"] += " Expect 7.3% a year."
    chat = fake_chat([{"paragraphs": bad}, {"paragraphs": good}])
    out = ex.explain(prof, p, "en", chat=chat)
    assert (out["writer"], out["attempts"]) == ("llm", 2)
    assert "number 7.3 is not in the reason codes" in chat.calls[1]


def test_model_that_keeps_failing_falls_back_to_the_template():
    prof, p = built(3)
    chat = fake_chat([{"paragraphs": [{"reasons": ["level"], "text": "Buy now, 12% guaranteed"}]}])
    out = ex.explain(prof, p, "es", chat=chat)
    assert out["writer"] == "template (model rejected)" and out["attempts"] == 2
    assert out["problems"] and ex.check(out["paragraphs"], out["reasons"], "es") == []


def test_model_not_running_falls_back_and_says_so():
    prof, p = built(3)
    out = ex.explain(prof, p, "en", chat=fake_chat([RuntimeError("Is Ollama running?")]))
    assert out["writer"] == "template (model rejected)" and out["attempts"] == 1
    assert out["problems"][0].startswith("model unavailable")


def test_unknown_language_is_refused():
    prof, p = built(3)
    with pytest.raises(ValueError):
        ex.explain(prof, p, "fr")


def test_disclaimer_and_esg_are_fixed_wording_added_by_code():
    # The model forgets the disclaimer (most common problem in the first eval): still accepted,
    # because code appends the fixed disclaimer and ESG paragraphs; its own versions are dropped.
    prof, p = built(3, Q14="c")
    reasons = build_reasons(prof, p)
    tpl = ex.template(reasons, "en")
    body = [x for x in tpl if not set(x["reasons"]) <= set(ex.FIXED_IDS)]
    own_disclaimer = {"reasons": ["disclaimer"], "text": "Nothing here is risky at all."}
    out = ex.explain(prof, p, "en", chat=fake_chat([{"paragraphs": [*body, own_disclaimer]}]))
    assert (out["writer"], out["attempts"]) == ("llm", 1)
    assert "Nothing here is risky" not in str(out["paragraphs"])
    assert [x["reasons"] for x in out["paragraphs"][-2:]] == [["esg"], ["disclaimer"]]


def test_known_limit_numbers_are_checked_for_existence_not_position(case):
    # KNOWN LIMIT (README → Limitations): swapping two real figures, or a claim without numbers,
    # still passes. This test documents it; a stronger checker should make it fail.
    reasons, paragraphs = case
    risk = next(r for r in reasons if r["id"] == "risk")["facts"]
    cost = next(r for r in reasons if r["id"] == "cost")["facts"]["portfolio_yearly_cost_pct"]
    swapped = copy.deepcopy(paragraphs)
    vol = risk["expected_volatility_pct"]
    swapped[0]["text"] += f" Volatility {cost}% and cost {vol}%. It is guaranteed and safe."
    assert ex.check(swapped, reasons, "en") == []
