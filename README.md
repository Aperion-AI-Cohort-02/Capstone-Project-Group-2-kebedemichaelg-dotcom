# Facilities Maintenance & Spend Assistant

**Aperion AI Cohort 2 — Group 2 capstone**

Connects HVAC requests and scheduled service to contract evidence, manager approvals, and verified spending — demonstrated end to end without touching any real vendor or financial system.

```
Ticket or due service → Contract review → Manager approval
Vendor coordination → Service verification → Invoice review → Budget update
```

**Scope:** one fictional building, one HVAC contract, a mock inbox/outbox, no real payments. All data is team-authored and fictional.

## Core rules the code enforces

- **The graph, not the model, decides what happens next.** AI specialists are read-only: they retrieve, extract and draft.
- **Manager decisions fit the situation.** Not always Approve / Reject: each of the 45 test cases has its own options (`app/guards/decisions.py`). Only "proceed" options can run anything; hold, reject and route options never write.
- **Every send or write is a proposal first.** The manager's decision is bound to the *exact* action, recipient, amount and record version; any change invalidates it. The approver's current role is checked on the server, and revoked or expired decisions are rechecked right before execution (`app/guards/approvals.py`).
- **Write once.** A double-click or retry returns the existing record instead of sending or posting again. Invoices are de-duplicated by vendor + normalized invoice number.
- **Two status tracks.** Service status (what the employee sees) and finance status are separate (`app/models.py`).
- **Money moves only when it should.** Approved quote → *committed*; matched, approved invoice → *actual*; mismatch → nothing changes (`app/finance/`).

Acceptance example (case #33, `tests/test_control_cases.py`): quote approved at $1,200 → invoice for $1,350 is flagged with a $150 difference and actuals stay at $0. The manager then chooses: hold, approve $1,350 openly, or reject the $150 and post $1,200.

## Test cases

The 45 proposed controls are in [`eval/test_cases.md`](eval/test_cases.md). Tests for a case are named by its number, e.g. `test_case_33_...` in `tests/test_control_cases.py`. List what's covered with `pytest -q -k test_case --collect-only`.

## Project structure

```
app/
  api/main.py               FastAPI runner: start / resume a work order
  api/dashboard.py          Dashboard data (read-only); page in api/static/dashboard.html
  graph/
    routing.py              Code chooses the next allowed step (the model never does)
    nodes.py                analyze -> decide -> draft -> execute
    workflow.py             LangGraph wiring with the manager interrupt
    engine.py               Start / resume; LangGraph, or a fallback runner
  specialists/
    contract.py             Contract specialist: answers only from in-effect clauses, with citations
    ticket_reply.py         Ticket & reply specialist: extracts facts, drafts messages
  llm.py                    Shared model (Claude), no tools, JSON-schema output, step limit
  finance/
    invoice_matching.py     Invoice vs. work order, vendor, amount, verification
    budget.py               Commitments, actuals, CapEx/OpEx, forecast
  guards/decisions.py       Manager options for each of the 45 situations
  guards/approvals.py       Decision binding, role/expiry checks, write-once execution
  guards/writes.py          The only code that sends (simulated) email or posts costs
  models.py                 Statuses and allowed transitions
  db.py                     SQLite schema (business records, approvals, audit log)
  config.py                 Settings from environment variables
  contracts.py              Parse contract clauses; filter by date, site, vendor
  data_loader.py            Validate fixtures and load them into SQLite
  evaluation/               Eval runner, scoring, keyword-router baseline
data/                       Fictional data, see data/README.md
  contracts/                HVAC contract + amendment
  fixtures/                 Sites, vendors, users, tickets, emails, quotes, invoices, budget
eval/
  README.md                 How the evaluation works; label review checklist
  test_cases.md             The 45 proposed controls, by category
  scenarios/                24 labeled scenarios: dev.json (8), held_out.json (16)
  contract_questions/       20 contract questions with expected answers and citations
  results/                  Saved evaluation reports
tests/                      pytest suite
traces/                     Saved run traces (commit demo_*.json only)
```

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # then fill in values; never commit .env
```

Build the demo database from the fictional data:

```bash
python -m app.data_loader
```

Run the tests:

```bash
pytest -q
```

Run the evaluation (see eval/README.md):

```bash
python -m app.evaluation --system baseline --split dev
```

Run the API and dashboard:

```bash
python -m uvicorn app.api.main:app --reload
```

On Windows, use the project's Python: `.venv\Scripts\python -m uvicorn app.api.main:app --reload`.

- Dashboard: http://localhost:8000/dashboard
- API docs: http://localhost:8000/docs

The dashboard shows work orders, the manager's decision queue (with the options for each
situation), invoice checks, the budget (actual, committed, planned), the simulated outbox, the
audit log and saved evaluation results. It changes nothing by itself: starting a run and
recording a decision use the same `/start` and `/resume` endpoints and guards as any client.
Invoice checks run without the AI model; tickets, messages and contract citations need
`ANTHROPIC_API_KEY` in `.env`.

To reset the demo data, run `python -m app.data_loader` again.

### With Docker

```bash
docker compose up --build                 # API on port 8000
docker compose --profile test run tests   # run the test suite
```

## Team workflow

1. Pull `main` before starting: `git pull`.
2. Work on a branch named after your workstream: `git checkout -b data/fixtures`, `graph/approval-gate`, etc.
3. Run `pytest -q` before pushing. Don't merge red tests into `main`.
4. Open a pull request; one teammate reviews before merging.
5. Never commit `.env`, API keys, or real names, emails or company data.

## Workstreams

| Workstream | Covers | Owner |
|---|---|---|
| Data & labels | Contract + amendment, fixtures, 24 scenarios, 20 contract questions, label review | TBD |
| Core logic | DB loading, state transitions, invoice matching, budget & forecast, tests | TBD |
| AI & graph | Retrieval with citations, specialists, LangGraph flow, approval pause/resume | TBD |
| Packaging & docs | API, Docker, README, technical report, system card, slides, backup recording | TBD |

## Final deliverables

GitHub repository and README · Docker setup · tests and a saved run trace · technical report and system card · AI-use disclosure · demo slides and backup recording · peer evaluations.

Presentation: **December 19, 2026** (subject to Classroom updates).
