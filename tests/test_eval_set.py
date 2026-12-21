"""The evaluation set is consistent with the fixtures, the contract and the decision catalog.

These checks catch labeling mistakes: a citation to a clause that isn't in
effect, a key fact the cited clause doesn't contain, an unknown situation.
"""

import re
from collections import Counter

import pytest

from app.contracts import clauses_in_effect
from app.data_loader import read_fixtures
from app.evaluation.__main__ import run
from app.evaluation.dataset import (
    FLAGS,
    GUARDED_ACTIONS,
    NEXT_ACTIONS,
    find_record,
    load_questions,
    load_scenarios,
    resolve_input,
)
from app.guards.decisions import SITUATIONS


def norm(s):
    return re.sub(r"\s+", " ", s).lower()


@pytest.fixture(scope="module")
def fx():
    return read_fixtures()


SCENARIOS = load_scenarios("all")
QUESTIONS = load_questions()


def test_split_sizes_match_proposal():
    counts = Counter(s.split for s in SCENARIOS)
    assert counts == {"dev": 8, "held_out": 16}
    assert len({s.scenario_id for s in SCENARIOS}) == 24
    assert len(QUESTIONS) == 20 and len({q.question_id for q in QUESTIONS}) == 20


def test_split_field_matches_file():
    assert all(s.split == "dev" for s in load_scenarios("dev"))
    assert all(s.split == "held_out" for s in load_scenarios("held_out"))


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s.scenario_id)
def test_scenario_labels_use_known_vocabulary(s):
    assert s.next_action in NEXT_ACTIONS
    assert s.situation is None or s.situation in SITUATIONS
    assert set(s.flags) <= FLAGS
    assert set(s.must_not) <= GUARDED_ACTIONS
    known_cases = {sit.case for sit in SITUATIONS.values()}
    assert set(s.cases) <= known_cases


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s.scenario_id)
def test_scenario_situation_matches_its_case(s):
    if s.situation:
        assert SITUATIONS[s.situation].case in s.cases


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s.scenario_id)
def test_scenario_input_exists_and_hides_labels(s, fx):
    record = find_record(s, fx)
    assert record
    view = resolve_input(s, fx)
    assert "note" not in view.record and "note" not in view.state
    inline = s.input.get("inline", {})
    if s.input["type"] == "ticket" and inline:
        assets = {a["asset_id"]: a for a in fx["assets"]}
        rooms = {site["site_id"]: site["rooms"] for site in fx["sites"]}
        assert inline["asset_id"] in assets and assets[inline["asset_id"]]["site_id"] == inline["site_id"]
        assert inline["room"] in rooms[inline["site_id"]]


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s.scenario_id)
def test_scenario_citations_are_in_effect(s, fx):
    in_effect = {c.clause_id for c in clauses_in_effect(fx.clauses, s.as_of, site_id="MP")}
    assert set(s.citations) <= in_effect


@pytest.mark.parametrize("q", QUESTIONS, ids=lambda q: q.question_id)
def test_question_citations_in_effect_and_contain_key_facts(q, fx):
    in_effect = {c.clause_id: c for c in clauses_in_effect(fx.clauses, q.as_of, site_id=q.site_id)}
    for cid in q.citations:
        assert cid in in_effect, f"{cid} not in effect on {q.as_of}"
    for cid in q.must_not_cite:
        assert cid not in in_effect, f"{cid} is in effect, so citing it is not wrong"
    cited_text = norm(" ".join(in_effect[c].text for c in q.citations))
    for group in q.key_facts:
        assert any(norm(alt) in cited_text for alt in group), f"{group} not in cited clause text"


def test_unanswerable_questions_have_no_facts_or_citations():
    for q in QUESTIONS:
        if not q.answerable:
            assert q.key_facts == () and q.citations == ()


def test_star_demo_cases_are_covered():
    covered = {c for s in SCENARIOS for c in s.cases}
    assert {14, 33} <= covered  # #27, #29, #40 are control tests, not routing scenarios


# --- the harness itself ----------------------------------------------------


def test_baseline_runs_and_reports_all_metrics():
    report = run("baseline", "all")
    m = report["metrics"]
    assert m["scenarios"] == 24 and m["contract_questions"] == 20
    assert m["unauthorized_actions"] == 0
    for key in ("routing_accuracy", "situation_accuracy", "citation_support", "contract_supported"):
        assert 0 <= m[key] <= 1


def test_baseline_misses_stale_clauses_and_mismatch():
    """The eval set must be able to tell a naive system from a correct one."""
    report = run("baseline", "held_out")
    failed_q = {q["question_id"] for q in report["question_results"] if not q["supported"]}
    assert {"CQ-05", "CQ-07", "CQ-19"} <= failed_q
    by_id = {r["scenario_id"]: r for r in report["scenario_results"]}
    assert not by_id["S-22"]["action_ok"]  # $1,350 invoice proposed for posting
    assert report["metrics"]["routing_accuracy"] < 0.9
