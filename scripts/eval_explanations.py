"""
eval_explanations.py — how often does the local model write a faithful explanation? (P5-M5)

PLAN
  1. For each synthetic investor (data/eval/personas_<set>.json) and each language: score the
     answers (pending follow-ups get their prudent answer "a"), build the portfolio, and ask the
     local Ollama model for the explanation (explain.explain with a real chat function).
  2. Record for every case: passed on the first try, passed after the retry, or rejected twice
     (the user would see the built-in sentences), plus the problems and the seconds it took.
  3. Report the three rates per language, the most common problems, and the time per case.
     The fund market is the real store if it exists (--store), else the synthetic demo market:
     the check does not depend on which funds are picked, and CI has no store.

USAGE (CMD, Ollama running):
    python scripts\\eval_explanations.py                       dev set × en, es, ca
    python scripts\\eval_explanations.py --limit 5 --languages ca
    python scripts\\eval_explanations.py --store data\\store\\funds.sqlite --json results.json
    set OLLAMA_MODEL=llama3.1:8b   (before the command, to try another model)
"""

import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

from portfolio_builder import portfolio as pf
from portfolio_builder.demo import demo_market
from portfolio_builder.explain import LANGUAGES, explain
from portfolio_builder.llm import DEFAULT_CHAT_MODEL, OLLAMA_CHAT_URL, ollama_chat
from portfolio_builder.scoring import score

EVAL = Path(__file__).resolve().parents[1] / "data" / "eval"


# GOAL:   fail in one second, with the fix, when Ollama is not there.
# HOW:    GET /api/tags on the Ollama server and look for the model.
# RESULT: None, or SystemExit with what to do.
def require_ollama(model: str) -> None:
    tags_url = OLLAMA_CHAT_URL.removesuffix("/api/chat") + "/api/tags"
    try:
        with urllib.request.urlopen(tags_url, timeout=5) as r:
            names = {m["name"] for m in json.loads(r.read())["models"]}
    except OSError as e:
        sys.exit(f"Ollama is not reachable at {tags_url} ({e}). Start the Ollama app first.")
    if model not in names and f"{model}:latest" not in names:
        sys.exit(f"Ollama has no model {model!r}. Run: ollama pull {model}")


def problem_kind(problem: str) -> str:
    """'number 7.3 is not in the reason codes' → 'invented number', etc."""
    for pattern, kind in [
        (r"^number ", "invented number"),
        (r"is not cited$", "required reason missing"),
        (r"does not exist$", "made-up reason id"),
        (r"^text looks like", "wrong language"),
        (r"^model unavailable", "model error"),
        (r"^empty reply", "empty reply"),
    ]:
        if re.search(pattern, problem):
            return kind
    return "other"


# GOAL:   one row per (investor, language).
# HOW:    score → (prudent follow-ups) → build → explain with the model; time each case.
# RESULT: list of dicts (id, language, level, outcome, attempts, problems, seconds).
def run(personas: list[dict], languages: list[str], market, chat) -> list[dict]:
    universe, rets = market
    rows = []
    for p in personas:
        prof = score(p["answers"], p.get("follow_ups"))
        if prof.pending_follow_ups:
            follow = {**(p.get("follow_ups") or {}), **dict.fromkeys(prof.pending_follow_ups, "a")}
            prof = score(p["answers"], follow)
        built = pf.build(prof.level, universe, rets, esg_preference=prof.esg_preference)
        for lang in languages:
            t0 = time.perf_counter()
            out = explain(prof, built, lang, chat=chat)
            seconds = time.perf_counter() - t0
            outcome = (
                "first try"
                if out["writer"] == "llm" and out["attempts"] == 1
                else "after retry"
                if out["writer"] == "llm"
                else "rejected"
            )
            rows.append(
                {
                    "id": p["id"],
                    "language": lang,
                    "level": prof.level,
                    "outcome": outcome,
                    "attempts": out["attempts"],
                    "problems": out["problems"],
                    "seconds": round(seconds, 1),
                }
            )
            print(
                f"  {p['id']} {lang}  level {prof.level}  {outcome:<11} {seconds:5.1f}s", flush=True
            )
    return rows


def summarise(rows: list[dict], model: str, market_name: str) -> dict:
    by_lang = {}
    for lang in sorted({r["language"] for r in rows}, key=LANGUAGES.index):
        sub = [r for r in rows if r["language"] == lang]
        c = Counter(r["outcome"] for r in sub)
        by_lang[lang] = {
            "n": len(sub),
            "first_try": round(c["first try"] / len(sub), 3),
            "after_retry": round(c["after retry"] / len(sub), 3),
            "rejected": round(c["rejected"] / len(sub), 3),
        }
    kinds = Counter(problem_kind(p) for r in rows for p in r["problems"])
    return {
        "model": model,
        "market": market_name,
        "cases": len(rows),
        "by_language": by_lang,
        "faithful_shown": round(sum(r["outcome"] != "rejected" for r in rows) / len(rows), 3),
        "problems_in_rejected_or_retried": dict(kinds.most_common()),
        "seconds_median": sorted(r["seconds"] for r in rows)[len(rows) // 2],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="dev", help="personas_<set>.json (dev, heldout or heldout2)")
    ap.add_argument("--languages", default=",".join(LANGUAGES))
    ap.add_argument("--limit", type=int, default=0, help="first N investors only")
    ap.add_argument("--store", type=Path, help="real fund store (default: synthetic demo market)")
    ap.add_argument("--json", type=Path, help="write summary + rows here")
    args = ap.parse_args()

    model = DEFAULT_CHAT_MODEL
    require_ollama(model)
    personas = json.loads((EVAL / f"personas_{args.set}.json").read_text("utf-8"))["personas"]
    personas = personas[: args.limit] if args.limit else personas
    languages = [x for x in args.languages.split(",") if x]
    if args.store:
        con = sqlite3.connect(f"file:{args.store}?mode=ro", uri=True)
        market, market_name = pf.load_inputs(con), f"store {args.store.name}"
        con.close()
    else:
        market, market_name = demo_market(), "synthetic demo market"

    print(f"model {model} · {len(personas)} investors × {languages} · {market_name}")
    rows = run(personas, languages, market, ollama_chat(model))
    summary = summarise(rows, model, market_name)

    print("\n--- explanations shown to the user are always checked; the question is who wrote them")
    print(f"{'language':<10}{'cases':>6}{'model, 1st try':>16}{'after retry':>13}{'rejected':>10}")
    for lang, s in summary["by_language"].items():
        print(
            f"{lang:<10}{s['n']:>6}{s['first_try']:>16.0%}{s['after_retry']:>13.0%}"
            f"{s['rejected']:>10.0%}"
        )
    print(f"\nmodel text shown (passed the check): {summary['faithful_shown']:.0%}")
    print("problems found:", summary["problems_in_rejected_or_retried"] or "none")
    print(f"median seconds per case: {summary['seconds_median']}")
    if args.json:
        args.json.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), "utf-8")
        print(f"saved {args.json}")


if __name__ == "__main__":
    main()
