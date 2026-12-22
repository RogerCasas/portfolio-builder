"""The explanation eval script, with a fake model (CI has no Ollama)."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import eval_explanations as ev  # noqa: E402

from portfolio_builder import explain as ex  # noqa: E402
from portfolio_builder.demo import demo_market  # noqa: E402


def test_problem_kinds():
    assert ev.problem_kind("number 7.3 is not in the reason codes") == "invented number"
    assert ev.problem_kind("reason 'disclaimer' is not cited") == "required reason missing"
    assert ev.problem_kind("text looks like 'es', expected 'ca'") == "wrong language"
    assert ev.problem_kind("model unavailable: boom") == "model error"


def test_run_and_summary_with_a_fake_model():
    # The fake model copies the template; in Catalan it adds an invented number, so Catalan is
    # rejected twice while English passes on the first try.
    def chat(system, user, schema):
        reasons = json.loads(user.split("Reason codes:\n", 1)[1].split("\n\nYour previous")[0])
        lang = "en" if "English" in system else "ca"
        paragraphs = ex.template(reasons, lang)
        if lang == "ca":
            paragraphs[0]["text"] += " 99 %"
        return {"paragraphs": paragraphs}

    personas = json.loads((ROOT / "data/eval/personas_dev.json").read_text("utf-8"))["personas"]
    rows = ev.run(personas[:3], ["en", "ca"], demo_market(), chat)
    s = ev.summarise(rows, "fake", "demo")
    assert s["by_language"]["en"]["first_try"] == 1.0
    assert s["by_language"]["ca"]["rejected"] == 1.0
    assert s["faithful_shown"] == 0.5
    assert s["problems_in_rejected_or_retried"] == {"invented number": 3}
