"""
Questionnaire scoring: answers → hidden sub-scores → suitability level 1–5 (P5-M3).

PLAN (rules from QUESTIONNAIRE.md, approved by Roger 2026-12-16)
  1. Points: each option carries 0–4 points on one area (H horizon, C capacity for loss,
     K knowledge and experience, T risk tolerance). Q14 (sustainability) is a preference,
     not a score.
  2. Sub-score per area = mean points ÷ 4 × 100.
  3. Limits: tolerance level and capacity level from the sub-score bands (0–19 → 1 … 80–100 → 5);
     horizon cap from Q1 only; knowledge cap = 3 when K < 25.
  4. Final level = min(tolerance, capacity, horizon cap, knowledge cap). The limit(s) equal to the
     final level are "binding" and become the first reason code ("level 3 because of your horizon").
  5. Consistency checks X1–X5 (ESMA suitability guidelines para 51). Each one raises a flag;
     X1–X4 come with a follow-up question. Until a follow-up is answered it is reported as pending
     and the PRUDENT reading applies. Answers: X1 and X3 can only keep or lower the level; X2
     keeps the lower of the two answers to the fall question; X4 uses the answer the user says
     describes them better (that is how the guidelines want contradictions resolved: by asking).
  Pure functions, no I/O: the API and the persona eval both call score().
"""

from dataclasses import asdict, dataclass, field
from typing import Any

from portfolio_builder.questionnaire import load_questionnaire

LEVEL_NAMES = {1: "Conservative", 2: "Moderate", 3: "Balanced", 4: "Dynamic", 5: "Aggressive"}
SCORED_AREAS = ("H", "C", "K", "T")
# Q1 options → max level. 10+ years allows level 5: equity funds' KIDs recommend holding ≥ 5 years,
# so 10–20 years is twice that (changed from d → 4 on 2026-12-22 after dev persona P06).
HORIZON_CAP = {"a": 1, "b": 2, "c": 3, "d": 5, "e": 5}
KNOWLEDGE_CAP_BELOW = 25  # K sub-score under this → knowledge cap
KNOWLEDGE_CAP = 3
ESG = {"a": "none", "b": "exclusions", "c": "promotes_esg", "d": "sustainable_objective"}


@dataclass
class Flag:
    id: str
    message: str
    follow_up: str | None  # id of the follow-up question, if one is asked
    resolution: str = "pending"  # "pending" | "confirmed" | "made_prudent" | "warning"


@dataclass
class Profile:
    level: int
    level_name: str
    binding: list[str]  # which limits set the level: tolerance / capacity / horizon / knowledge
    limits: dict[str, int]
    sub_scores: dict[str, float]
    esg_preference: str
    flags: list[Flag] = field(default_factory=list)
    pending_follow_ups: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def band(score: float) -> int:
    """0–19 → 1, 20–39 → 2, 40–59 → 3, 60–79 → 4, 80–100 → 5."""
    return min(5, int(score // 20) + 1)


def _points_table() -> dict[str, tuple[str, dict[str, int | None]]]:
    q = load_questionnaire()
    return {
        item["id"]: (item["area"], {o["id"]: o["points"] for o in item["options"]})
        for item in q["questions"]
    }


# GOAL:   reject incomplete or invented answers early, with a clear message.
# HOW:    every question must be answered with one of its option ids.
# RESULT: ValueError naming the first problem.
def validate(answers: dict[str, str]) -> None:
    table = _points_table()
    missing = [qid for qid in table if qid not in answers]
    if missing:
        raise ValueError(f"missing answers: {', '.join(missing)}")
    for qid, opt in answers.items():
        if qid not in table:
            raise ValueError(f"unknown question {qid}")
        if opt not in table[qid][1]:
            raise ValueError(f"{qid}: unknown option {opt!r}")


def sub_scores(points: dict[str, int], dropped: frozenset[str] = frozenset()) -> dict[str, float]:
    table = _points_table()
    out = {}
    for area in SCORED_AREAS:
        vals = [points[qid] for qid, (a, _) in table.items() if a == area and qid not in dropped]
        out[area] = round(sum(vals) / len(vals) / 4 * 100, 1)
    return out


# GOAL:   the whole profile from the 14 answers (+ any follow-up answers).
# HOW:    points → sub-scores → limits; checks may adjust points/limits prudently; then the min.
# RESULT: Profile (level, binding limits, sub-scores, ESG preference, flags, pending follow-ups).
def score(answers: dict[str, str], follow_ups: dict[str, str] | None = None) -> Profile:
    validate(answers)
    follow_ups = follow_ups or {}
    table = _points_table()
    points = {qid: table[qid][1][opt] for qid, opt in answers.items() if table[qid][0] != "S"}
    flags: list[Flag] = []
    dropped: set[str] = set()  # answers disowned in a follow-up (X4)
    extra_caps: dict[str, int] = {}  # limit name → cap imposed by a check

    s = sub_scores(points)
    horizon_cap = HORIZON_CAP[answers["Q1"]]

    # X1 — needs the money soon but accepts big swings.
    if answers["Q1"] == "a" and s["T"] >= 60:
        fu = follow_ups.get("X1")
        f = Flag("X1", "Short horizon (< 2 years) but high risk tolerance.", "X1")
        if fu == "b":
            f.resolution = "confirmed"  # horizon cap (1) still applies: prudence keeps it
        else:
            f.resolution = "made_prudent" if fu == "a" else "pending"
            extra_caps["tolerance"] = 2
        flags.append(f)

    # X2 — little knowledge but high risk tolerance (ESMA para 51's own example).
    if s["K"] < KNOWLEDGE_CAP_BELOW and s["T"] >= 60:
        fu = follow_ups.get("X2")
        f = Flag("X2", "Little investment knowledge but high risk tolerance.", "X2")
        if fu is not None:
            redo = table["Q10"][1].get(fu)
            if redo is None:
                raise ValueError(f"X2: unknown option {fu!r}")
            if redo < points["Q10"]:
                points["Q10"] = redo
                f.resolution = "made_prudent"
            else:
                f.resolution = "confirmed"
        flags.append(f)  # pending X2 changes nothing: the knowledge cap already limits the level

    # X3 — "emergency cushion" but a horizon of 2+ years. (Was "10+ years" until the first
    # held-out run, 2026-12-22: H09, an emergency fund with a 5–10-year horizon, scored 3.)
    if answers["Q2"] == "a" and answers["Q1"] != "a":
        fu = follow_ups.get("X3")
        f = Flag("X3", "Emergency money with a long horizon.", "X3")
        if fu == "b":
            f.resolution = "confirmed"
        else:
            f.resolution = "made_prudent" if fu == "a" else "pending"
            horizon_cap = 1  # money that may be needed at short notice
        flags.append(f)

    # X4 — reaction to a fall and chosen range disagree by 3+ points.
    if abs(points["Q10"] - points["Q11"]) >= 3:
        fu = follow_ups.get("X4")
        f = Flag("X4", "Reaction to a fall and preferred range of results disagree.", "X4")
        # The user says which answer describes them; the other one is DROPPED from the tolerance
        # mean (not copied over it, which would count one answer twice). Until answered, the
        # higher (less prudent) of the two is dropped.
        lower_q = "Q10" if points["Q10"] <= points["Q11"] else "Q11"
        higher_q = "Q11" if lower_q == "Q10" else "Q10"
        keep_q = {"a": "Q10", "b": "Q11"}.get(fu) if fu else None
        if keep_q is None:
            f.resolution = "pending"
            keep_q = lower_q
        else:
            f.resolution = "made_prudent" if keep_q == lower_q else "confirmed"
        dropped.add(higher_q if keep_q == lower_q else lower_q)
        flags.append(f)

    # X5 — almost no cushion and most savings invested: warning + capacity cap, no question.
    if answers["Q3"] == "a" and answers["Q4"] == "a":
        flags.append(
            Flag("X5", "Less than a month of savings left and > 75 % invested.", None, "warning")
        )
        extra_caps["capacity"] = 2

    s = sub_scores(points, frozenset(dropped))
    limits = {
        "tolerance": band(s["T"]),
        "capacity": band(s["C"]),
        "horizon": horizon_cap,
        "knowledge": KNOWLEDGE_CAP if s["K"] < KNOWLEDGE_CAP_BELOW else 5,
    }
    for name, cap in extra_caps.items():
        limits[name] = min(limits[name], cap)
    level = min(limits.values())
    return Profile(
        level=level,
        level_name=LEVEL_NAMES[level],
        binding=[k for k, v in limits.items() if v == level],
        limits=limits,
        sub_scores=s,
        esg_preference=ESG[answers["Q14"]],
        flags=flags,
        pending_follow_ups=[
            f.follow_up for f in flags if f.resolution == "pending" and f.follow_up
        ],
    )
