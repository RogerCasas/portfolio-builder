"""
eval_profiles.py — score the synthetic investors and compare with their expected level (P5-M3).

PLAN
  1. Load data/eval/personas_<set>.json (dev: used to fix the rules; heldout: frozen, run only
     at milestones, never used to decide a fix — same discipline as fund-doc-assistant).
  2. Score each persona with its answers and follow-up answers.
  3. Report: exact level accuracy, within-one accuracy, mean signed error (negative = we are more
     prudent than the expected level), expected flags found, ESG preference, and a confusion table.

USAGE:  python scripts\\eval_profiles.py            (dev)
        python scripts\\eval_profiles.py --set heldout
        python scripts\\eval_profiles.py --json      (metrics only, for CI)
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from portfolio_builder.scoring import score

EVAL = Path(__file__).resolve().parents[1] / "data" / "eval"


def evaluate(personas: list[dict]) -> tuple[list[dict], dict]:
    rows = []
    for p in personas:
        prof = score(p["answers"], p.get("follow_ups"))
        got_flags = {f.id for f in prof.flags}
        rows.append(
            {
                "id": p["id"],
                "expected": p["expected_level"],
                "got": prof.level,
                "binding": "+".join(prof.binding),
                "flags_ok": set(p.get("expected_flags", [])) <= got_flags,
                "esg_ok": p.get("expected_esg", "none") == prof.esg_preference,
                "pending": prof.pending_follow_ups,
            }
        )
    n = len(rows)
    err = [r["got"] - r["expected"] for r in rows]
    metrics = {
        "n": n,
        "exact": sum(e == 0 for e in err) / n,
        "within_1": sum(abs(e) <= 1 for e in err) / n,
        "mean_signed_error": sum(err) / n,
        "flags_found": sum(r["flags_ok"] for r in rows) / n,
        "esg_ok": sum(r["esg_ok"] for r in rows) / n,
    }
    return rows, metrics


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="dev", choices=["dev", "heldout", "heldout2"])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    data = json.loads((EVAL / f"personas_{a.set}.json").read_text(encoding="utf-8"))
    rows, m = evaluate(data["personas"])
    if a.json:
        print(json.dumps(m))
        return
    print(f"--- {a.set}: {m['n']} personas")
    print(f"{'id':5} exp got  binding                         flags esg")
    for r in rows:
        mark = "" if r["got"] == r["expected"] else "  <--"
        print(
            f"{r['id']:5} {r['expected']:>3} {r['got']:>3}  {r['binding']:30}  "
            f"{'ok' if r['flags_ok'] else 'MISS':5} {'ok' if r['esg_ok'] else 'MISS'}{mark}"
        )
    print(
        f"\nexact {m['exact']:.0%} · within one {m['within_1']:.0%} · "
        f"mean signed error {m['mean_signed_error']:+.2f} · flags {m['flags_found']:.0%} · "
        f"ESG {m['esg_ok']:.0%}"
    )
    conf = Counter((r["expected"], r["got"]) for r in rows)
    print(
        "\nconfusion (rows expected, columns got)\n     " + " ".join(f"{g:>3}" for g in range(1, 6))
    )
    for e in range(1, 6):
        print(f"  {e}  " + " ".join(f"{conf.get((e, g), 0):>3}" for g in range(1, 6)))


if __name__ == "__main__":
    main()
