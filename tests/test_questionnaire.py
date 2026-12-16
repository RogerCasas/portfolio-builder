"""Structural checks on questionnaire_v1.json (the design rules in QUESTIONNAIRE.md)."""

from portfolio_builder.questionnaire import AREAS, load_questionnaire

Q = load_questionnaire()["questions"]


def test_fourteen_unique_questions():
    assert len(Q) == 14
    assert len({q["id"] for q in Q}) == 14


def test_every_question_has_4_or_5_options_and_a_known_area():
    for q in Q:
        assert q["area"] in AREAS, q["id"]
        assert 4 <= len(q["options"]) <= 5, q["id"]


def test_scored_options_use_0_to_4_points():
    for q in Q:
        if q["area"] == "S":  # sustainability is a preference, not a score
            assert all(o["points"] is None for o in q["options"])
            continue
        pts = [o["points"] for o in q["options"]]
        assert all(isinstance(p, int) and 0 <= p <= 4 for p in pts), q["id"]
        assert max(pts) == 4, q["id"]  # every scored question can reach the top


def test_no_self_rating_wording():
    # ESMA paras 30, 44-47: don't ask clients to rate their own risk tolerance or knowledge.
    banned = ("rate your", "on a scale", "how much risk do you", "how experienced are you")
    for q in Q:
        assert not any(b in q["text"].lower() for b in banned), q["id"]
