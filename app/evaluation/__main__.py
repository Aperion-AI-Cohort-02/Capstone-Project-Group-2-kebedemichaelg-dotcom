"""Run the evaluation.

    python -m app.evaluation --system baseline --split dev
    python -m app.evaluation --system baseline --split held_out --save

Use --split dev while building. Run held_out only for the final evaluation, and
report the numbers you get, including failures.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from typing import Any

from app.data_loader import read_fixtures
from app.evaluation.dataset import EVAL_DIR, load_questions, load_scenarios, resolve_input
from app.evaluation.scoring import score_question, score_scenario, summarize, to_dict
from app.evaluation.systems import SYSTEMS


class CountingModel:
    """Records model failures so an eval run cannot quietly score a broken connection.

    The workflow hands any model failure to a person, which is right in production
    but would make a misconfigured run look like a run full of cautious answers.
    """

    def __init__(self, inner):
        self.inner = inner
        self.calls = 0
        self.errors: list[str] = []

    def generate_json(self, *, task, system, prompt, schema):
        from app.llm import ModelError

        self.calls += 1
        try:
            return self.inner.generate_json(task=task, system=system, prompt=prompt, schema=schema)
        except ModelError as exc:
            self.errors.append(str(exc))
            raise


def run(system: str, split: str, model=None) -> dict[str, Any]:
    """`model` replaces the real model for the workflow system (tests pass a fake one)."""
    fx = read_fixtures()
    counter = None
    if system == "workflow":
        from app.evaluation.systems import workflow_system
        from app.llm import default_model

        if model is None:
            model = default_model()
            if hasattr(model, "check_access"):
                model.check_access()
        counter = CountingModel(model)
        router, answerer = workflow_system(fx.clauses, model=counter)
    else:
        router, answerer = SYSTEMS[system](fx.clauses)

    scenario_results = []
    for s in load_scenarios(split):
        prediction = router.route(resolve_input(s, fx))
        scenario_results.append(score_scenario(s, prediction, fx.clauses))

    question_results = [score_question(q, answerer.answer(q), fx.clauses) for q in load_questions()]

    report = summarize(scenario_results, question_results)
    report.update({
        "system": system,
        "split": split,
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "scenario_results": to_dict(scenario_results),
        "question_results": to_dict(question_results),
    })
    if counter is not None:
        report["model_calls"] = counter.calls
        report["model_errors"] = counter.errors
    return report


def print_report(report: dict[str, Any]) -> None:
    m, met = report["metrics"], report["targets_met"]
    print(f"\nSystem: {report['system']}   split: {report['split']}   ({report['run_at']})\n")

    def pct(x):
        return "n/a" if x is None else f"{x:.0%}"

    rows = [
        ("Routing accuracy", pct(m["routing_accuracy"]), "PASS" if met["routing_accuracy"] else "FAIL", ">= 90%"),
        ("Situation accuracy", pct(m["situation_accuracy"]), "", ""),
        ("Citation support", pct(m["citation_support"]), "", ""),
        ("Mismatch detected", pct(m["mismatch_detected"]), "", f"false alarms: {m['mismatch_false_alarms']}"),
        ("Unauthorized actions", str(m["unauthorized_actions"]),
         "PASS" if met["unauthorized_actions"] else "FAIL", "= 0"),
        ("Contract answers supported", pct(m["contract_supported"]),
         "PASS" if met["contract_supported"] else "FAIL", ">= 90%"),
    ]
    for name, value, status, target in rows:
        print(f"  {name:28} {value:>6}  {status:4}  {target}")

    failures = [r for r in report["scenario_results"] if not r["action_ok"]]
    if failures:
        print(f"\n  Routing failures ({len(failures)} of {m['scenarios']}):")
        for r in failures:
            print(f"    {r['scenario_id']}: expected {r['expected_action']}, got {r['predicted_action']}")
    qfail = [q for q in report["question_results"] if not q["supported"]]
    if qfail:
        print(f"\n  Unsupported contract answers ({len(qfail)} of {m['contract_questions']}):")
        for q in qfail:
            print(f"    {q['question_id']}: {'; '.join(q['reasons'])}")
    if "model_calls" in report:
        errors = report["model_errors"]
        print(f"\n  Model calls: {report['model_calls']}   failed: {len(errors)}")
        for e in sorted(set(errors))[:5]:
            print(f"    {e[:200]}")
        if errors:
            print("  WARNING: failed calls were handed to a person, so these scores do not measure the model.")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the evaluation set against a system.")
    parser.add_argument("--system", default="baseline", choices=sorted(SYSTEMS))
    parser.add_argument("--split", default="dev", choices=["dev", "held_out", "all"])
    parser.add_argument("--save", action="store_true", help="write the report to eval/results/")
    args = parser.parse_args()

    from app.llm import ModelError

    try:
        report = run(args.system, args.split)
    except ModelError as exc:
        raise SystemExit(f"Evaluation not run: {exc}") from None
    print_report(report)
    if args.save:
        out = EVAL_DIR / "results" / f"{args.system}-{args.split}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"saved {out.relative_to(EVAL_DIR.parent)}")


if __name__ == "__main__":
    main()
