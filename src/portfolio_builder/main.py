"""
FastAPI entry point for portfolio-builder (P5-M1 skeleton).

PLAN
  1. Create the app with metadata so /docs is useful.
  2. GET /health for Docker HEALTHCHECK and the CI smoke test.
  3. GET /questionnaire serves the questions without their hidden points.
  4. POST /profile turns the answers (+ follow-up answers) into a suitability profile (M3).
  5. POST /portfolio: answers → profile → model portfolio from the local fund store (M4).
     The store is built by the scripts (it is not in the repo or the Docker image), so without
     it the endpoint answers 503 with the commands to build it.
  6. The portfolio comes with an explanation in plain words (M5): built-in sentences by
     default, or the local Ollama model when PB_EXPLAINER=ollama, always checked against the
     reason codes (explain.py).
  7. GET / serves the questionnaire page (static/index.html).
"""

import os
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from portfolio_builder import __version__
from portfolio_builder import portfolio as pf
from portfolio_builder.demo import demo_market
from portfolio_builder.explain import LANGUAGES, explain
from portfolio_builder.llm import ollama_chat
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


PAGE = Path(__file__).with_name("static") / "index.html"


# GOAL:   the questionnaire page for people (the API docs stay at /docs).
# HOW:    serve the single static HTML file shipped inside the package.
# RESULT: GET / → the page.
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def page() -> str:
    return PAGE.read_text(encoding="utf-8")


# GOAL:   cheap liveness check. HOW: fixed JSON, no external calls. RESULT: {"status": "ok", ...}.
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


# GOAL:   let the front end render the questionnaire.
# HOW:    public_view() strips areas and points; ?language=es|ca gives the translated texts.
# RESULT: questions + options + follow-ups, no scores.
@app.get("/questionnaire")
def questionnaire(language: str = "en") -> dict[str, Any]:
    if language not in LANGUAGES:
        raise HTTPException(status_code=422, detail=f"language must be one of {LANGUAGES}")
    return public_view(language)


class ProfileRequest(BaseModel):
    answers: dict[str, str] = Field(description="question id → option id, e.g. {'Q1': 'c'}")
    follow_ups: dict[str, str] = Field(default_factory=dict, description="e.g. {'X4': 'a'}")


class PortfolioRequest(ProfileRequest):
    language: str = Field(default="en", description="explanation language: en, es or ca")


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


STORE = Path(
    os.environ.get("PB_STORE", Path(__file__).resolve().parents[2] / "data/store/funds.sqlite")
)


# GOAL:   load the universe and weekly returns once per process, not once per request.
# HOW:    lru_cache around portfolio.load_inputs(); a missing store or universe table → 503 with
#         the commands that build it. PB_DEMO_MARKET=1 uses the synthetic demo market instead
#         (Docker demo, no CNMV data). Tests replace this dependency with the demo market.
# RESULT: (universe, weekly returns).
@lru_cache(maxsize=1)
def _load_market(path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return pf.load_inputs(con)
    finally:
        con.close()


def get_market() -> tuple[pd.DataFrame, pd.DataFrame]:
    if os.environ.get("PB_DEMO_MARKET") == "1":  # synthetic "DEMO FUND" market (Docker demo)
        return demo_market()
    try:
        return _load_market(str(STORE))
    except (sqlite3.Error, pd.errors.DatabaseError) as e:
        raise HTTPException(
            status_code=503,
            detail="Fund store not built. Run scripts/fetch_cnmv.py, build_store.py and "
            "build_metrics.py first (see README).",
        ) from e


# GOAL:   the whole journey in one call: answers → profile → model portfolio.
# HOW:    score(); while follow-up questions are pending the portfolio is withheld (the level
#         could still change), otherwise portfolio.build() for the level and ESG preference.
# RESULT: {"profile": ..., "portfolio": ... or None, "explanation": ... or None}.
@app.post("/portfolio")
def portfolio(
    req: PortfolioRequest, market: tuple[pd.DataFrame, pd.DataFrame] = Depends(get_market)
) -> dict[str, Any]:
    if req.language not in LANGUAGES:
        raise HTTPException(status_code=422, detail=f"language must be one of {LANGUAGES}")
    try:
        prof = score(req.answers, req.follow_ups)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if prof.pending_follow_ups:
        return {"profile": prof.to_dict(), "portfolio": None, "explanation": None}
    universe, rets = market
    built = pf.build(prof.level, universe, rets, esg_preference=prof.esg_preference)
    chat = ollama_chat() if os.environ.get("PB_EXPLAINER") == "ollama" else None
    words = explain(prof, built, req.language, chat=chat)
    return {"profile": prof.to_dict(), "portfolio": built.to_dict(), "explanation": words}
