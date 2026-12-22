# portfolio-builder

[![CI](https://github.com/RogerCasas/portfolio-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/RogerCasas/portfolio-builder/actions/workflows/ci.yml)

> **Educational demo, not investment advice.** Synthetic users only; no real client data.

**Status: in progress (milestone 3 of 6: questionnaire scoring).**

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
Fund data comes from the CNMV's public [download of individual fund information](https://www.cnmv.es/Portal/Publicaciones/descarga-informacion-individual): monthly XML files covering every Spanish investment fund (registry and daily prices), plus June and December files with each fund's official category, fees, TER, returns and volatility. The repo ships scripts that download and load the data locally, and never commits the CNMV files (see the CNMV legal notice).

```
python scripts\fetch_cnmv.py        downloads data/raw/cnmv/YYYYMM.zip (2020 → now)
python scripts\build_store.py       loads them into data/store/funds.sqlite
python scripts\build_metrics.py     risk/return metrics, asset classes, investable universe
```
Since 2020 that comes to about 1,430 live funds, 4,500 share classes and 4.7 million weekday prices (about 1 minute and 215 MB).

## Questionnaire scoring
`POST /profile` turns the 14 answers into four hidden sub-scores: horizon, capacity for loss, knowledge and experience, and risk tolerance. The user never sees the points. Each sub-score sets a limit, and **the risk level (1–5) is the lowest of them**. The app also names the limit that decided it ("level 2 because of your horizon"), which becomes the first reason in the explanation. Five consistency checks follow the ESMA suitability guidelines (para 51): for example, "emergency money" with a long horizon, or a reaction to a fall that contradicts the chosen range of results. Each check asks a follow-up question, and until it's answered the prudent reading applies.

**Evaluation on synthetic investors.** Each investor has a plain-language story, 14 answers and an expected level, written before the scorer was first run. There are 20 dev investors (used to fix rules) and 10 frozen held-out investors, the same discipline as in fund-doc-assistant.
| Set | Exact level | Within one | Notes |
|---|---|---|---|
| Dev (20) | 20 / 20 | 20 / 20 | after 2 rule changes: 10–20-year horizon allows level 5; a disowned answer is dropped, not copied |
| **Held-out (10), first run** | **9 / 10** | 9 / 10 | the miss was an emergency fund with a 5–10-year horizon scored 3 instead of 1. That rule was widened afterwards, so this held-out set is now spent |

Property tests over random questionnaires check that the level is always the minimum of the limits and never above the horizon cap. They also check that a bolder answer never lowers the level, unless it creates a contradiction.

## Fund metrics and the investable universe
For every share class with at least 2 years of prices in the last 5 years, the app computes the annualised return and volatility, the maximum drawdown, and **its own PRIIPs market-risk class (1–7)**. That class uses the Cornish-Fisher VaR → VaR-equivalent volatility method from Delegated Regulation (EU) 2017/653, Annex II. Each fund gets an asset class from its CNMV category. Where the category is missing, or contradicts how the fund actually behaves, the asset class comes from the fund's name or volatility instead.

The investable universe keeps funds that are alive, have recent prices and at least 3 years of history, are in euros and have at least €10 M in their sub-fund. It drops guaranteed and target-maturity funds and keeps one share class per sub-fund (the one with the most investors). That leaves **about 1,030 funds**.

**Checked against real KIDs** (15 Spanish funds from [fund-doc-assistant](https://github.com/RogerCasas/fund-doc-assistant)):
| Check | Result |
|---|---|
| Our risk class = the KID's SRI | 12 / 15 exact, 15 / 15 within one class (all 3 misses are one class *lower*; the KID's SRI also adds credit risk and the manager's judgement) |
| CNMV total expense ratio (last 4 quarters) vs the KID's ongoing costs | median gap 0.01–0.03 percentage points (depends on which semester's file is newest), 14 / 15 within 0.1 |

## Licence
MIT
