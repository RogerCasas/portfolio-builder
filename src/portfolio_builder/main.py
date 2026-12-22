"""
FastAPI entry point for portfolio-builder (P5-M1 skeleton).

PLAN
  1. Create the app with metadata so /docs is useful.
  2. GET /health for Docker HEALTHCHECK and the CI smoke test.
  3. GET /questionnaire serves the questions without their hidden points.
  4. POST /profile turns the answers (+ follow-up answers) into a suitability profile (M3).
  Later milestones add POST /portfolio (M4–M5).
"""

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from portfolio_builder import __version__
from portfolio_builder.questionnaire import public_view
from portfolio_builder.scoring import score

# GOAL:   one application object that uvicorn (local) and Docker (CMD) both start.
# HOW:    FastAPI() with metadata; the version comes from the package.
# RESULT: `uvicorn portfolio_builder.main:app` serves the API and /docs.
app = FastAPI(
    title="portfolio-builder",
    version=__version__,
    description=(
        "Educational demo, not investment advice: scenario questions → suitability profile → "
        "explainable model portfolio from CNMV open data."
    ),
)


# GOAL:   cheap liveness check. HOW: fixed JSON, no external calls. RESULT: {"status": "ok", ...}.
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


# GOAL:   let the front end render the questionnaire.
# HOW:    public_view() strips areas and points. RESULT: questions + options, no scores.
@app.get("/questionnaire")
def questionnaire() -> dict[str, Any]:
    return public_view()


class ProfileRequest(BaseModel):
    answers: dict[str, str] = Field(description="question id → option id, e.g. {'Q1': 'c'}")
    follow_ups: dict[str, str] = Field(default_factory=dict, description="e.g. {'X4': 'a'}")


# GOAL:   score a completed questionnaire.
# HOW:    scoring.score(); bad input (missing/unknown answers) → 422 with the reason.
# RESULT: level 1–5, binding limits, sub-scores, ESG preference, flags, pending follow-ups.
#         The front end shows the pending follow-up questions and posts again with their answers.
@app.post("/profile")
def profile(req: ProfileRequest) -> dict[str, Any]:
    try:
        return score(req.answers, req.follow_ups).to_dict()
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
