"""
Questionnaire loader (P5-M1).

PLAN
  1. The questions live in data/questionnaire_v1.json, not in code, so wording can change
     without touching the scoring logic (and translations can be added at M5).
  2. load_questionnaire() reads and caches it; public_view() removes the hidden points,
     because the user must never see scores (ESMA suitability guidelines: neutral layout).
  3. Scoring, consistency checks and levels come in P5-M3 (scoring.py).
"""

import json
from functools import cache
from importlib.resources import files
from typing import Any

AREAS = ("H", "C", "K", "T", "S")  # horizon, capacity, knowledge, tolerance, sustainability


# GOAL:   one parsed copy of the questionnaire per process.
# HOW:    importlib.resources finds the JSON inside the installed package (works in Docker too);
#         @cache keeps the result.
# RESULT: dict with "version", "questions" (list of {id, area, text, options[{id, text, points}]}).
@cache
def load_questionnaire() -> dict[str, Any]:
    raw = files("portfolio_builder").joinpath("data/questionnaire_v1.json").read_text("utf-8")
    return json.loads(raw)


# GOAL:   what the browser is allowed to see.
# HOW:    copy each question keeping only ids and texts (drop "area" and "points").
# RESULT: the same questions with no hint of how answers are scored.
def public_view() -> dict[str, Any]:
    q = load_questionnaire()
    return {
        "version": q["version"],
        "questions": [
            {
                "id": item["id"],
                "text": item["text"],
                "options": [{"id": o["id"], "text": o["text"]} for o in item["options"]],
            }
            for item in q["questions"]
        ],
        # follow-up questions (consistency checks) have no points, so they are shown as they are
        "followups": [
            {
                "id": f["id"],
                "text": f["text"],
                "options": [{"id": o["id"], "text": o["text"]} for o in f["options"]],
            }
            for f in q.get("followups", [])
        ],
    }
