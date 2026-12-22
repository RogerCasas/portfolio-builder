"""Scoring rules, consistency checks and properties that must hold for ANY answers."""

import json
import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portfolio_builder.main import app
from portfolio_builder.questionnaire import load_questionnaire
from portfolio_builder.scoring import band, score

QS = load_questionnaire()["questions"]
OPTS = {q["id"]: [o["id"] for o in q["options"]] for q in QS}
AREA = {q["id"]: q["area"] for q in QS}
LADDER_QS = [q for q in OPTS if AREA[q] in ("H", "C", "T") or q == "Q9"]  # options ordered 0→4


def middle() -> dict[str, str]:
    a = {q: "c" for q in OPTS}
    a.update(Q7="b", Q8="a", Q14="a")
    return a


def random_answers(rng: random.Random) -> dict[str, str]:
    return {q: rng.choice(opts) for q, opts in OPTS.items()}


def test_band_edges():
    assert [band(x) for x in (0, 19.9, 20, 59.9, 60, 80, 100)] == [1, 1, 2, 3, 4, 5, 5]


def test_middle_answers_give_balanced_with_named_limits():
    p = score(middle())
    assert (p.level, p.level_name) == (3, "Balanced")
    assert set(p.binding) == {"tolerance", "capacity", "horizon"}
    assert p.flags == [] and p.esg_preference == "none"


def test_validation_errors():
    a = middle()
    del a["Q5"]
    with pytest.raises(ValueError, match="missing answers: Q5"):
        score(a)
    with pytest.raises(ValueError, match="unknown option"):
        score({**middle(), "Q1": "z"})


def test_knowledge_cap_limits_a_bold_novice():
    a = {
        **middle(),
        "Q7": "d",
        "Q8": "d",
        "Q9": "a",
        "Q1": "e",
        "Q3": "e",
        "Q4": "e",
        "Q5": "e",
        "Q6": "e",
        "Q10": "c",
        "Q11": "d",
        "Q12": "d",
        "Q13": "d",
    }
    p = score(a)
    assert p.limits["knowledge"] == 3 and p.level == 3 and "knowledge" in p.binding


def test_x1_short_horizon_risk_lover():
    a = {**middle(), "Q1": "a", "Q10": "e", "Q11": "e", "Q12": "e", "Q13": "e"}
    p = score(a)
    assert p.level == 1 and p.pending_follow_ups == ["X1"]
    assert score(a, {"X1": "a"}).flags[0].resolution == "made_prudent"
    assert score(a, {"X1": "b"}).level == 1  # confirming never lifts the horizon cap


def test_x3_emergency_money_needed_soon():
    a = {**middle(), "Q1": "e", "Q2": "a"}
    assert score(a).level == 1 and score(a).pending_follow_ups == ["X3"]
    assert score(a, {"X3": "a"}).level == 1
    assert score(a, {"X3": "b"}).level == 3  # separate cushion: horizon cap back to 5


def test_x4_disowned_answer_is_dropped_not_copied():
    a = {**middle(), "Q10": "e", "Q11": "a", "Q12": "c", "Q13": "b"}  # 4 vs 0
    pending = score(a)
    assert pending.pending_follow_ups == ["X4"]
    # T without Q10: (0 + 2 + 1) / 3 / 4 * 100 = 25
    assert pending.sub_scores["T"] == 25.0
    assert score(a, {"X4": "b"}).sub_scores["T"] == 25.0
    assert score(a, {"X4": "a"}).sub_scores["T"] == 58.3  # (4 + 2 + 1) / 3 / 4


def test_x5_no_cushion_caps_capacity():
    a = {**middle(), "Q3": "a", "Q4": "a", "Q5": "e", "Q6": "e"}
    p = score(a)
    assert p.limits["capacity"] <= 2 and any(f.id == "X5" for f in p.flags)


def test_esg_preference_is_reported_not_scored():
    base = score(middle())
    green = score({**middle(), "Q14": "d"})
    assert green.esg_preference == "sustainable_objective"
    assert green.sub_scores == base.sub_scores and green.level == base.level


# ---- properties over many random questionnaires ------------------------------------------


def test_level_is_always_the_minimum_limit():
    rng = random.Random(7)
    for _ in range(500):
        p = score(random_answers(rng))
        assert p.level == min(p.limits.values()) and 1 <= p.level <= 5
        assert p.level <= p.limits["horizon"]


def test_bolder_answer_never_lowers_the_level_unless_it_creates_a_contradiction():
    rng = random.Random(11)
    checked = 0
    for _ in range(400):
        a = random_answers(rng)
        before = score(a)
        for q in LADDER_QS:
            i = OPTS[q].index(a[q])
            if i == len(OPTS[q]) - 1:
                continue
            bolder = score({**a, q: OPTS[q][i + 1]})
            new_flags = {f.id for f in bolder.flags} - {f.id for f in before.flags}
            if new_flags:
                continue  # a new contradiction is handled prudently on purpose (see X4 test)
            checked += 1
            assert bolder.level >= before.level, (a, q)
    assert checked > 1000


def test_personas_files_are_complete():
    root = Path(__file__).resolve().parents[1] / "data" / "eval"
    ids = set()
    for name in ("personas_dev.json", "personas_heldout.json"):
        for p in json.loads((root / name).read_text(encoding="utf-8"))["personas"]:
            assert p["id"] not in ids and 1 <= p["expected_level"] <= 5
            ids.add(p["id"])
            score(p["answers"], p.get("follow_ups"))  # valid answers
    assert len(ids) == 30


def test_profile_endpoint_round_trip():
    client = TestClient(app)
    a = {**middle(), "Q10": "e", "Q11": "a"}
    r = client.post("/profile", json={"answers": a})
    assert r.status_code == 200 and r.json()["pending_follow_ups"] == ["X4"]
    r2 = client.post("/profile", json={"answers": a, "follow_ups": {"X4": "a"}})
    assert r2.json()["pending_follow_ups"] == []
    bad = client.post("/profile", json={"answers": {"Q1": "a"}})
    assert bad.status_code == 422 and "missing answers" in bad.json()["detail"]


def test_dev_personas_regression():
    # Guard against regressions on the DEV set only. The held-out set is never a test target.
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("ev", root / "scripts" / "eval_profiles.py")
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    data = json.loads((root / "data/eval/personas_dev.json").read_text(encoding="utf-8"))
    _, m = ev.evaluate(data["personas"])
    assert m["exact"] == 1.0 and m["flags_found"] == 1.0 and m["esg_ok"] == 1.0
