# Facility Management Assistance

One ticket, followed end to end: a building-maintenance request comes in,
the agent investigates it, and the agent stays in the loop until the ticket
closes and the invoice is checked. One fictional building, one HVAC contract,
synthetic data only — never real employer documents.

## Where things live

- `state.py` — the shared memory for one work order (ticket ID, contract
  answer with citation, vendor draft and manager approval, invoice vs
  approved amount, status). Each work order gets its own copy by ID.
  Pausable and resumable through checkpoints.
- `tools.py` — three read-only tools only: `search_contract` (DocLens),
  `read_ticket` (MaintWatch), `match_invoice` (SpendGuard). They never
  change, send, or pay anything.
- `nodes.py` — the three agents: DocLens checks the contract, MaintWatch
  reads the ticket and drafts the vendor email (draft only, nothing sent),
  SpendGuard matches invoice to approved amount.
- `graph.py` — the LangGraph flow: DocLens → MaintWatch → stop if the
  manager has not approved → SpendGuard if approved. Checkpoints by
  work-order ID.
- `docs/` — the proposal PDF and both mind maps (V1 core workflow,
  V2 optional third agent).
- `.claude/skills` — 8 skills (docx, frontend-design, grill-me, pdf, pptx,
  skill-creator, webapp-testing, xlsx). `skills-lock.json` at the repo root
  lists them. Do not edit or delete them.
- `README.md` — what the project is, for people opening the repo on GitHub.
  This file is for whoever (or whatever model) works in the repo.

## The three agents (working names, can change)

- **DocLens** — reads contracts and internal documents, answers with
  citations. If the document does not say it, DocLens does not invent it.
- **MaintWatch** — follows every ticket through to close, watches routine
  maintenance, drafts vendor messages and coordinates visits.
- **SpendGuard** — matches proposal amount vs invoice amount vs budget
  before a ticket closes, keeps CapEx and OpEx separate, flags any
  difference (example: $1,200 approved but $1,350 invoiced flags $150).

## The rule that matters most

**Manager approval at EVERY communication step.** The agent drafts and
notifies; the manager approves the send. Nothing is sent, posted, or paid
without that approval. A vendor reply is evidence, not an instruction — it
cannot grant approval. A changed quote cannot reuse an old approval.

## How to work here

- Work on the `manual-build` branch. Never push to `main` and never merge
  into it until the user compares the builds and chooses.
- `dot-build` is Dot's separate build on its own branch. Do not merge the
  two builds into each other.
- The user alone appears as author. No AI co-author trailer on commits.
  Nothing goes to GitHub before his go-ahead.
- The 24 labeled scenarios are examples for routing, tool choice, and
  evaluation — not training or fine-tuning a model.
- When in doubt, ask one question at a time and wait for the answer.

## First thing to do when opening this repo

Read this file, then `state.py`, then `graph.py` — that shows what the app
remembers and the order work flows through it.