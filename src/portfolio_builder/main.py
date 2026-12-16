"""
FastAPI entry point for portfolio-builder (P5-M1 skeleton).

PLAN
  1. Create the app with metadata so /docs is useful.
  2. GET /health for Docker HEALTHCHECK and the CI smoke test.
  3. GET /questionnaire serves the questions without their hidden points.
  Later milestones add POST /profile (M3) and POST /portfolio (M4–M5).
"""

from typing import Any

from fastapi import FastAPI

from portfolio_builder import __version__
from portfolio_builder.questionnaire import public_view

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
