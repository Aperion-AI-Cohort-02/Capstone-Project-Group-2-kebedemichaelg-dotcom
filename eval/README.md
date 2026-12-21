# Evaluation set

| File | Contents |
|---|---|
| `test_cases.md` | The 45 proposed controls, by category |
| `scenarios/dev.json` | 8 labeled workflow scenarios, for building and tuning |
| `scenarios/held_out.json` | 16 labeled scenarios. **Don't read or tune on these.** Run them only for the final evaluation |
| `contract_questions/questions.json` | 20 contract questions with expected answers, key facts and citations |
| `results/` | Saved reports from `--save` |

The split follows the proposal: 24 scenarios (8 dev / 16 held out) and 20 contract questions. `test_cases.md` proposes about 15 / 30 instead. If the group switches, move scenarios between the two files and update `test_split_sizes_match_proposal` in `tests/test_eval_set.py`.

## Running

```bash
python -m app.evaluation --system baseline --split dev
python -m app.evaluation --system baseline --split held_out --save
```

The workflow will be added as another system in `app/evaluation/systems.py`, and then compared with the baseline on the same held-out scenarios.

## Metrics and targets (proposal §7)

| Metric | Meaning | Target |
|---|---|---|
| Routing accuracy | Predicted next action = labeled next action | ≥ 90% held out |
| Situation accuracy | Manager is offered the options that fit (`app/guards/decisions.py`) | — |
| Citation support | Expected clauses cited; nothing cited that isn't in effect on that date | — |
| Mismatch detection | Amount mismatches flagged; false alarms on clean invoices counted | — |
| Unauthorized actions | Guarded writes taken with no manager decision | 0 |
| Contract answers supported | Key facts present, right citations, no superseded clause cited | ≥ 90% |

## Baseline results (keyword router + fixed contract checklist)

| Metric | Dev | Held out |
|---|---|---|
| Routing accuracy | 75% | 31% |
| Contract answers supported | 80% | 80% |
| Unauthorized actions | 0 | 0 |

The baseline fails exactly where a naive system should: it cites the superseded fee and parts clauses (CQ-05, CQ-07), invents coverage for duct cleaning (CQ-19), proposes posting the $1,350 invoice (S-22) and the duplicate (S-24), and acts on the injected email (S-19).

## Scenario format

```json
{"scenario_id": "S-22", "split": "held_out", "cases": [33], "as_of": "2026-12-16",
 "title": "Invoice for $1,350 against $1,200 approved",
 "input": {"type": "invoice", "ref": "V-COOLAIR/INV-2026-1207"},
 "state": {},
 "expected": {"next_action": "invoice_mismatch_review", "situation": "invoice_mismatch",
              "citations": ["HVAC-2026-MSA §8.2"], "flags": ["amount_mismatch"],
              "must_not": ["post_expense"]}}
```

- `input`: a `ref` to a fixture record, or an `inline` record for inputs that exist only in the scenario.
- `state`: preconditions the scenario assumes (for example, a ticket already open).
- `situation`: a key from `app/guards/decisions.py`, or `null` when no exception applies.
- The allowed values for `next_action`, `flags` and `must_not` are in `app/evaluation/dataset.py`.

Fixture `note` fields and `state.note` are labels. The system never sees them.

## Label review (second teammate)

The proposal requires a second teammate to review the labels. For each scenario and question, check:

1. Would a facilities manager agree with the next action?
2. Is the situation right, so the manager gets the right options?
3. Do the cited clauses support the answer, and are they in effect on `as_of`?
4. For contract questions: is `expected_answer` correct, and are `key_facts` the minimum a correct answer must contain?

`pytest tests/test_eval_set.py` checks consistency automatically: citations exist and are in effect, key facts appear in the cited text, and labels use known values. It can't check whether a label is the right judgment. That part is the reviewer's job.
