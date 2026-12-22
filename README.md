# portfolio-builder

[![CI](https://github.com/RogerCasas/portfolio-builder/actions/workflows/ci.yml/badge.svg)](https://github.com/RogerCasas/portfolio-builder/actions/workflows/ci.yml)

> **Educational demo, not investment advice.** Synthetic users only; no real client data.

**Status: complete (6 of 6 milestones).** Built in December 2026 as a learning project.

## Business problem
Before a bank recommends investments, EU rules (MiFID II) require it to assess the client's knowledge and experience, financial situation and capacity for loss, objectives, risk tolerance, and sustainability preferences. Self-assessment questions ("rate your risk tolerance from 1 to 10") are unreliable, and the step from a profile to a concrete portfolio is often a black box.

## What I built
1. **A scenario questionnaire:** 14 everyday questions, each with 4–5 options. Answers map to hidden sub-scores, and consistency checks ask follow-up questions when answers contradict each other.
2. **A suitability profile:** the risk level is the lowest of tolerance, capacity, horizon and knowledge limits, and the app says which limit decided it.
3. **A model portfolio from Spanish funds:** the fund pool comes from the CNMV's open data files (daily prices, costs, holdings). The app sets asset-class ranges per level and weights funds with a risk-budget method.
4. **An explanation for every choice:** the code makes all decisions, and a local LLM only puts the reasons into words. Every number in the text is checked against the computed reasons.

I built it to understand how a bank turns a suitability questionnaire into a portfolio, and how to make each step testable and explainable.

## Result
- **Questionnaire → risk level:** 20 / 20 on the dev investors; on investors the rules had never seen, 9 / 10 and then 10 / 12 exact, and every miss within one level. All but one miss were on the prudent side.
- **Fund data:** about 990 Spanish funds from the CNMV's open files. Our own PRIIPs risk class matches the official KID on 12 of 15 funds and is within one class on all 15.
- **Portfolios:** five model portfolios of 5–9 funds that hit their target volatility (1.5 % to 12 %) at a yearly cost of about 0.2 %. In a 2020–2026 replay every level beat the median comparable Spanish fund with lower volatility (with honest caveats below).
- **Explanations:** EN / ES / CA, checked before they are shown. On 12 investors the prompt had never seen, the local model's text passed the check on the first try 94 % of the time, and after one retry 100 % of the time; the check caught one invented number.
- **Engineering:** FastAPI + a one-page web app, about 100 tests, CI, Docker, and a monthly explanation eval on GitHub Actions. No paid APIs: the language model runs locally (Ollama).

## Run locally
```
python -m venv .venv
.venv\Scripts\activate.bat        (Windows CMD)   ·   source .venv/bin/activate   (macOS/Linux)
pip install -e ".[dev]"
pytest -q
uvicorn portfolio_builder.main:app --reload     →  http://127.0.0.1:8000  (questionnaire page, EN / ES / CA)
                                                    http://127.0.0.1:8000/docs  (API)
```
Without the CNMV store, `set PB_DEMO_MARKET=1` (CMD) before `uvicorn` runs the whole journey on a small synthetic market. Its funds are named "DEMO FUND …", so nobody mistakes them for real ones. With Docker: `docker run -e PB_DEMO_MARKET=1 -p 8000:8000 portfolio-builder`.

## Data and terms of use
Fund data comes from the CNMV's public [download of individual fund information](https://www.cnmv.es/Portal/Publicaciones/descarga-informacion-individual): monthly XML files covering every Spanish investment fund (registry and daily prices), plus June and December files with each fund's official category, fees, TER, returns and volatility. The repo ships scripts that download and load the data locally, and never commits the CNMV files (see the CNMV legal notice).

```
python scripts\fetch_cnmv.py        downloads data/raw/cnmv/YYYYMM.zip (2020 → now)
python scripts\build_store.py       loads them into data/store/funds.sqlite
python scripts\build_metrics.py     risk/return metrics, asset classes, investable universe
python scripts\build_portfolios.py  the five model portfolios + backtest → data/store/portfolios.json
```
Since 2020 that comes to about 1,430 live funds, 4,500 share classes and 4.7 million weekday prices (about 1 minute and 215 MB).

## Questionnaire scoring
`POST /profile` turns the 14 answers into four hidden sub-scores: horizon, capacity for loss, knowledge and experience, and risk tolerance. The user never sees the points. Each sub-score sets a limit, and **the risk level (1–5) is the lowest of them**. The app also names the limit that decided it ("level 2 because of your horizon"), which becomes the first reason in the explanation. Five consistency checks follow the ESMA suitability guidelines (para 51): for example, "emergency money" with a long horizon, or a reaction to a fall that contradicts the chosen range of results. Each check asks a follow-up question, and until it's answered the prudent reading applies.

**Evaluation on synthetic investors.** Each investor has a plain-language story, 14 answers and an expected level, written before the scorer was first run. There are 20 dev investors (used to fix rules) and frozen held-out investors that are run only at milestones and never used to decide a fix, the same discipline as in fund-doc-assistant.
| Set | Exact level | Within one | Notes |
|---|---|---|---|
| Dev (20) | 20 / 20 | 20 / 20 | after 2 rule changes: 10–20-year horizon allows level 5; a disowned answer is dropped, not copied |
| **Held-out (10), first run** | **9 / 10** | 9 / 10 | the miss was an emergency fund with a 5–10-year horizon scored 3 instead of 1. That rule was widened afterwards, so this held-out set is now spent |
| **Held-out batch 2 (12), first run** | **10 / 12** | 12 / 12 | written and committed before any run. Both misses are one level more prudent than expected: a beginner who would sell everything in a fall (tolerance), and a buyer who needs the money in a year but says he could wait (the < 2-year horizon cap is kept on purpose). No rule was changed |

Property tests over random questionnaires check that the level is always the minimum of the limits and never above the horizon cap. They also check that a bolder answer never lowers the level, unless it creates a contradiction.

## Fund metrics and the investable universe
For every share class with at least 2 years of prices in the last 5 years, the app computes the annualised return and volatility, the maximum drawdown, and **its own PRIIPs market-risk class (1–7)**. That class uses the Cornish-Fisher VaR → VaR-equivalent volatility method from Delegated Regulation (EU) 2017/653, Annex II. Each fund gets an asset class from its CNMV category. Where the category is missing, or contradicts how the fund actually behaves, the asset class comes from the fund's name or volatility instead.

The investable universe keeps funds that are alive, have recent prices and at least 3 years of history, are in euros and have at least €10 M in their sub-fund. It drops guaranteed and target-maturity funds (including any fund with a year in its name, such as "Renta Fija 2027" or "Destino 2040", whatever its CNMV label says: 43 of them carried a plain bond label) and keeps one share class per sub-fund (the one with the most investors). That leaves **about 990 funds**.

**Checked against real KIDs** (15 Spanish funds from [fund-doc-assistant](https://github.com/RogerCasas/fund-doc-assistant)):
| Check | Result |
|---|---|
| Our risk class = the KID's SRI | 12 / 15 exact, 15 / 15 within one class (all 3 misses are one class *lower*; the KID's SRI also adds credit risk and the manager's judgement) |
| CNMV total expense ratio (last 4 quarters) vs the KID's ongoing costs | median gap 0.01–0.03 percentage points (depends on which semester's file is newest), 14 / 15 within 0.1 |

## Model portfolios
`scripts\build_portfolios.py` turns each risk level into a model portfolio in three steps, and every step can be checked by hand.

1. **Ranges per level.** Three building blocks: money market, bonds and equity. Mixed funds are left out because they would hide the real equity share. Each level has an equity range, a fixed money-market share and a target volatility. The equity share moves inside its range to meet the target: down when markets get wilder, up when they calm down. The range itself never moves.
2. **Fund picks by rules.** The cheapest funds come first, and a fund is skipped if it charges entry or exit fees, if its management group already has a fund in that block (two at most in the whole portfolio), or if its weekly returns correlate 0.90 or more with a fund already picked. Bond funds must move 1.5–6 % a year, so they take some rate or credit risk without being high-yield bets. Equity funds must correlate at least 0.80 with the average equity fund, which keeps out single-country and sector funds. Each holding carries the reason it was picked.
3. **Weights.** Inside each block, every fund adds the same share of risk (equal risk contribution), on a covariance matrix from 3 years of weekly returns shrunk with Ledoit-Wolf. The shrinkage matches scikit-learn to 12 decimals in the tests. Weekly returns are used rather than daily ones, because many Spanish funds price foreign assets a day late.

On the store built from CNMV data to August 2026:
| Level | Equity range | Equity | Bonds | Money market | Expected volatility (target) | Yearly cost |
|---|---|---|---|---|---|---|
| 1 Conservative | 0–10 % | 0 % | 60 % | 40 % | 1.5 % (1.5 %) | 0.17 % |
| 2 Moderate | 10–30 % | 19 % | 61 % | 20 % | 3.0 % (3 %) | 0.19 % |
| 3 Balanced | 30–55 % | 46 % | 44 % | 10 % | 6.0 % (6 %) | 0.20 % |
| 4 Dynamic | 55–80 % | 70 % | 25 % | 5 % | 9.0 % (9 %) | 0.21 % |
| 5 Aggressive | 80–100 % | 95 % | 5 % | 0 % | 12.0 % (12 %) | 0.22 % |

Each portfolio holds 5 to 9 funds. Rule-based picking from the cheapest end gives yearly costs of about 0.2 %, against a median of 1.5 % for Spanish equity funds and 0.8 % for bond funds. The expected volatility comes from the past 3 years and is not a forecast. The CNMV files carry no reliable sustainability (SFDR article 8/9) flag per fund, so an ESG preference is recorded and the portfolio says plainly that it could not be applied. That is the adaptation the ESMA guidelines ask firms to explain and record.

**Backtest.** The same script replays each portfolio from February 2020 to August 2026: it starts at the target weights, lets them drift with daily prices, and resets them every quarter. Funds launched later hand their weight to the other funds in their block until they start. The comparison is the median Spanish fund of the matching CNMV class over the same dates.
| Level | Return / year | Volatility | Worst fall | 2022 | Risk class | Median comparable fund: return, volatility, worst fall |
|---|---|---|---|---|---|---|
| 1 Conservative | 1.1 % | 1.1 % | −3.5 % | −2.5 % | 2 | bond: 0.8 %, 2.7 %, −10.4 % |
| 2 Moderate | 3.5 % | 3.2 % | −7.6 % | −4.5 % | 2 | mixed bond: 2.1 %, 4.8 %, −13.6 % |
| 3 Balanced | 6.8 % | 7.0 % | −16.2 % | −6.8 % | 3 | mixed equity: 4.8 %, 9.0 %, −22.1 % |
| 4 Dynamic | 9.7 % | 10.5 % | −23.6 % | −8.8 % | 3 | mixed equity: 4.8 %, 9.0 %, −22.1 % |
| 5 Aggressive | 12.6 % | 14.3 % | −31.1 % | −10.8 % | 4 | equity: 8.8 %, 16.8 %, −34.0 % |

How to read it, honestly:
- **This is not a track record.** The funds were picked with today's data, from funds that still exist, so the table shows how the rules' portfolios behaved, not what anyone could have earned by applying the rules in 2020. The comparison funds are survivors too, so both sides share that bias.
- About 0.6–1.3 points a year of the gap to the median fund is **cost**: these portfolios cost about 0.2 % a year, against 0.8–1.6 % for the typical fund. The rest comes from which funds the rules happened to pick (US index funds had a strong run), which is exactly the look-ahead the point above warns about.
- Levels 4 and 5 were more volatile than their targets (10.5 % vs 9 %, 14.3 % vs 12 %), because the window includes the March 2020 crash and the targets were set on the calmer last three years.
- In 2022 only one of the three bond funds existed yet, and it is a short-duration fund, so the replay understates how much bonds fell that year.

`POST /portfolio` runs the whole journey: answers → profile → portfolio. While a follow-up question is pending it returns the profile without a portfolio, because the level could still change. It reads the local store and answers 503 with the build commands if the store isn't there.

## Explanations
Every result comes with an explanation in English, Spanish or Catalan (`"language": "en" | "es" | "ca"` in `POST /portfolio`). The rule from [fund-doc-assistant](https://github.com/RogerCasas/fund-doc-assistant) applies: **the code decides, and the language model only phrases.**

1. **Reason codes.** The code first writes down every fact behind the result as data: the level and the limit that set it, any consistency check and how it was settled, the equity / bond / money-market split and its range, expected and target volatility, each fund with its weight, cost and rank, the total cost, the ESG adaptation and the disclaimer.
2. **A writer.** Built-in sentences in each language fill in those facts and always work, with no model, in CI and in Docker. With `PB_EXPLAINER=ollama`, a local model (Ollama, `qwen2.5:7b` by default) writes the text from the same reason codes instead.
3. **A faithfulness check** runs before anything is shown:
   - every number in the text must appear in the reason codes (rounding to a whole number or one decimal is allowed);
   - the required reasons (level, split, risk, cost, disclaimer, and ESG when stated) must be cited;
   - no made-up reason may be cited;
   - the text must be in the language that was asked for.

   A model text that fails gets one retry, with the problems listed. If it fails again, the built-in sentences are used, and the response says so (`writer`, `attempts`, `problems`). Nothing unchecked reaches the user.

Tests prove that the built-in sentences pass the check for every level in all three languages, and that the check catches an invented number, a missing disclaimer, a made-up reason and the wrong language. Fake model replies cover the retry, the fallback, and a model that isn't running. **How often does the local model pass?** `scripts\eval_explanations.py` runs every synthetic investor in all three languages through the local model. It counts how often the text passed the check on the first try, passed after the retry, or was rejected twice (the user then sees the built-in sentences), and which mistakes were most common. The same script runs monthly and on demand in the [Explanation eval](.github/workflows/eval.yml) workflow on a GitHub runner, with the synthetic market.

First run: `qwen2.5:7b` on a laptop CPU, 20 dev investors × 3 languages on the synthetic market, median 42 s per explanation.
| Language | Passed on the first try | Passed after the retry | Rejected twice → built-in sentences |
|---|---|---|---|
| English | 75 % | 20 % | 5 % |
| Spanish | 55 % | 40 % | 5 % |
| Catalan | 65 % | 25 % | 10 % |

93 % of the 60 model texts passed the check and would be shown. The check never caught an invented number or a wrong language. All 43 problems were paragraphs that left out a required reason, most often the disclaimer (19) and the cost (10). Two changes followed:
- The disclaimer and the ESG note are now always the fixed wording, added by code. Compliance text shouldn't be paraphrased anyway.
- The prompt now gives the model a paragraph plan to follow.

Second run, same setup after those two changes, median 26 s per explanation:
| Language | Passed on the first try | Passed after the retry | Rejected twice → built-in sentences |
|---|---|---|---|
| English | 100 % | 0 % | 0 % |
| Spanish | 95 % | 5 % | 0 % |
| Catalan | 100 % | 0 % | 0 % |

All 60 model texts passed the check (one after its retry); the only problems were 3 missing reasons in that one case. Read this with two caveats:
- **Part of the gain is code, not the model.** The disclaimer, the most common miss, can no longer be missed because code adds it. The model also writes less, which is why it is faster.
- **It is measured on the cases that drove the fix.** These are the same 20 dev investors whose mistakes shaped the prompt, so this is a tuned score, not a test score.

**Held-out run** (the test score): 12 new investors written and committed before any run, × 3 languages, median 23 s per explanation.
| Language | Passed on the first try | Passed after the retry | Rejected twice → built-in sentences |
|---|---|---|---|
| English | 100 % | 0 % | 0 % |
| Spanish | 92 % | 8 % | 0 % |
| Catalan | 92 % | 8 % | 0 % |

34 of 36 texts passed on the first try and the other 2 after the retry, so every model text could be shown. The retries were for 3 missing reasons and **one invented number, which the check caught**.

**"Passed" means passed this check, not "correct"**; see Limitations.

## Compliance: what this mirrors and what it is not
This is a study of how the rules shape a product, not a regulated tool.

**What it follows**
- **MiFID II suitability** (Directive 2014/65/EU art. 25(2); Delegated Regulation (EU) 2017/565 art. 54): it asks about knowledge and experience, financial situation including capacity for loss, objectives including horizon, risk tolerance and, since the 2021/1253 amendment, sustainability preferences.
- **ESMA guidelines on suitability (2022):** no self-rating questions; scenarios and ranges instead; consistency checks with follow-up questions (para 51); a prudent reading while an answer is pending; and when a sustainability preference can't be met, the firm says so and records it.
- **PRIIPs** (Delegated Regulation (EU) 2017/653, Annex II): the market-risk class of every fund and of every portfolio uses the regulation's Cornish-Fisher method.
- **Explainability:** every decision is made by code and carries its reason; the language model only phrases those reasons and is checked before anything is shown.

**What a real firm would still need (and this does not do)**
- Authorisation, an adviser who reviews and signs off, and a suitability report kept on record.
- Identity and anti-money-laundering checks, and real amounts for income, assets and debts instead of ranges.
- Product governance: matching each fund's target market to the client, and a full ex-ante costs and charges disclosure including taxes.
- Periodic reassessment of the client and rebalancing advice over time.
- Fund-level sustainability data, so an ESG preference can actually change the portfolio.

## Limitations
- **Synthetic investors only.** The levels were checked against 42 invented investors written by the developer, not real clients. They show the rules do what they say, not that the rules are right for real people.
- **The explanation check is narrow.** It proves that every number in the text exists somewhere in the reason codes, that the required reasons are cited and that the language is right. It does not prove that a number sits next to the right fact: a text that swaps the volatility and the cost would pass. It also doesn't catch claims without numbers, such as "guaranteed" or "safe". A test in `tests/test_explain.py` pins this down, so a stronger checker will show up as a change in that test. Until then, the built-in sentences are the default, and the model is opt-in (`PB_EXPLAINER=ollama`).
- **The backtest is not a track record** (look-ahead and survivorship; see Model portfolios).
- **The ESG preference is recorded but not applied**, because the public data has no reliable sustainability label per fund.
- **Asset classes are partly inferred.** Most come from the CNMV category; where it is missing or plainly contradicts the fund's behaviour, the name or the volatility decide. A rule that relabelled too eagerly was caught by a sister project and tightened (dollar and long-duration bond funds now keep their bond label).
- **Costs are the CNMV's TER.** For funds that invest in other funds, the TER may not fully include the costs of the underlying funds; this was not checked fund by fund.
- **Concentration.** The cheapest broad equity funds are mostly global or US index funds, so the equity block leans to the US, as world indices do. There is no explicit country or currency limit.
- **Data ends with the latest CNMV file** (August 2026 when the numbers above were computed) and is monthly; taxes are not modelled.

## Licence
MIT
