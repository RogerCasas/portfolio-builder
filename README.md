# portfolio-builder

[![CI](https://github.com/RogerCasas/portfolio-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/RogerCasas/portfolio-builder/actions/workflows/ci.yml)

> **Educational demo, not investment advice.** Synthetic users only; no real client data.

**Status: in progress (milestone 1 of 6).**

## Business problem
Before a bank recommends investments, EU rules (MiFID II) require it to assess the client's knowledge and experience, financial situation and capacity for loss, objectives, risk tolerance, and sustainability preferences. Self-assessment questions ("rate your risk tolerance from 1 to 10") are unreliable, and the step from a profile to a concrete portfolio is often a black box.

## What I'm building
1. **A scenario questionnaire:** 14 everyday questions, each with 4–5 options. Answers map to hidden sub-scores, and consistency checks ask follow-up questions when answers contradict each other.
2. **A suitability profile:** the risk level is the lowest of tolerance, capacity, horizon and knowledge limits, and the app says which limit decided it.
3. **A model portfolio from Spanish funds:** the fund pool comes from the CNMV's open data files (daily prices, costs, holdings). The app sets asset-class ranges per level and weights funds with a risk-budget method.
4. **An explanation for every choice:** the code makes all decisions, and a local LLM only puts the reasons into words. Every number in the text is checked against the computed reasons.

I built it to understand how a bank turns a suitability questionnaire into a portfolio, and how to make each step testable and explainable.

## Run locally
```
python -m venv .venv
.venv\Scripts\activate.bat        (Windows CMD)   ·   source .venv/bin/activate   (macOS/Linux)
pip install -e ".[dev]"
pytest -q
uvicorn portfolio_builder.main:app --reload     →  http://127.0.0.1:8000/docs
```

## Data and terms of use
Fund data comes from the CNMV's public download of individual fund information. The repo ships scripts that download it locally and never commits the CNMV files; see the CNMV legal notice.

## Licence
MIT
