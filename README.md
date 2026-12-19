# Facilities Maintenance & Spend Assistant

**Aperion AI · Cohort 2 · Group 2 capstone**

Report a facilities issue, check a work order, or find the contract behind a maintenance decision by asking in chat. Employees stay in the conversation; managers can open the relevant record or PDF beside it and review proposed actions before confirming them.

This is a **local classroom demo** using fictional records. It does not contact real vendors, send payments, or replace a production facilities system.

## The problem this project solves

A facilities request can start with a quick message like “The AC isn’t cooling.” If the location is missing, someone has to follow up before assigning the work. Later, the employee may have to ask again for an update. When a manager needs to review a charge, the work order, contract, quote, and invoice may live in separate places, leaving the manager to piece together what was requested, agreed to, and completed.

The assistant gives employees and managers one place to ask. It collects missing details before drafting a request, checks saved records for updates, and brings the relevant documents into the conversation for review. For example, the demo can flag a fictional $1,350 invoice against a $1,200 approved quote for a manager to review. It does not approve or pay the invoice.

## Design update from the original proposal

The original proposal aimed to connect facility requests and scheduled maintenance to contract evidence, manager approvals, service verification, and invoice review through a single work-order record. The pilot was scoped to **one fictional building, one HVAC contract, and two scenarios**: covered scheduled service and a repair requiring a vendor quote. It already included a language model for contract lookup and drafting updates. The proposal described FastAPI and a simple review screen, with simulated inbox and outbox workflows; it did not propose chat as the primary interface.

The current demo makes **chat the starting point for employees and Facilities managers**. Instead of navigating to a separate form, queue, or library for each task, users describe what they need. The assistant asks for missing details, checks authorized records, and opens supporting information beside the conversation. The demo now includes multiple fictional buildings and a six-contract library. Its evidence and approval goals are unchanged.

| Area | Original proposal | Current demo |
| --- | --- | --- |
| Employee requests | Begin from a ticket or due service. Use the model to extract facts, ask for missing details, and draft updates. | Describe an issue or ask for status in chat. Review the proposed request before submitting it. |
| Manager and contract review | Use work-order history, contract evidence, and a simple manager review screen. | Ask for ranked tickets or a contract in chat. The side panel shows the selected records or original PDF without repeating the list in chat. |
| Invoice and spending review | Match invoices to verified work and approved amounts. Track commitments, actuals, and forecasts without double-counting. | Ask for linked invoice payment status or spending. The system shows saved evidence and distinguishes a hold, approval, and simulated payment. The budget snapshot is separate from the simulated payment ledger; it is not a live accounting or forecasting system. |
| Control and data | Keep model helpers read-only, require an authenticated manager to approve the exact action, and use fictional records. | Retain server-side access checks and human confirmation. The model can interpret a request or explain evidence but cannot approve work or make payments. |

Chat is the main interface for the demonstrated employee and manager workflows, not a replacement for human approval. Controls remain for confirming actions, viewing originals, and downloading files. Account administration is separate. The proposal's vendor-coordination and budgeting goals are broader than the current demo; the walkthrough below describes only what is implemented for this demo.

**Reference:** *Facilities Maintenance & Spend Assistant* (original Group 2 proposal), Sections 2–5 and 8.

## What's new in this checkpoint

- The manager dashboard separates invoice holds, simulated payments, and approved-but-unpaid invoices from the undated sample budget. Do not add the sample figures to the ledger totals.
- The chat and results panes provide more room. An exact ticket retry returns the original ticket number, and managers can review matching reports without automatically linking them.
- Vendor follow-ups retain the vendor and time frame. Reports about hazards, changes in work scope, and unclear CapEx/OpEx costs receive explicit guidance.

Try these as a manager: **Open the dashboard**; **Who is our HVAC contractor?**; **How many times did they come out?**; **2026**; **What did we pay them?**

After starting the Docker demo as described below, you can load optional fictional contractor history:

```sh
docker compose --env-file .layout-b-compose.env exec backend python -m backend.src.facilities.db.demo_history --apply
```

This repeatable command adds fictional examples across six contractor categories to your demo volume. It does not make real payments. Do not run it against real data.

Local backend checks, the Room 204 walkthrough, and 29 interface tests passed. The full 52-case acceptance run is **not complete**. This is a classroom demo checkpoint, not a production release.

## Quick start

**Prerequisites:** Access to the classroom repository and Docker Desktop with Docker Compose. Run these commands from the repository root on the `manual-build` branch. Python is only needed on the host if you want to run the test scripts directly.

1. Copy [`.env.example`](.env.example) to `.layout-b-backend.env`. Set distinct local demo passwords (12+ characters) for `employee-a`, `employee-b`, and `manager` using the variables in that file. The template also includes optional assistant manager and access admin settings. Don't overwrite an existing setup; changing a seed password does not reset an existing account.
2. Create `.layout-b-compose.env` and set `FACILITIES_FRONTEND_KEY` to a freshly generated random secret of at least 24 characters. This is an internal service key, not a user password. Keep both files out of Git.
3. Leave `GEMINI_API_KEY` empty and set `FACILITIES_ADVISOR_CHAT_GEMINI=0` for saved-record mode. To use live Gemini, put your own key in the **backend** env file and set `FACILITIES_ADVISOR_CHAT_GEMINI=1`. Leave Gmail unconfigured for this walkthrough.
4. Start the demo:

   ```console
   docker compose --env-file .layout-b-compose.env up --build -d --wait
   ```

5. Open [the Facilities demo](http://127.0.0.1:8501) and sign in with the account and password you configured. First startup seeds fictional data in a dedicated Docker volume. Stop with `docker compose --env-file .layout-b-compose.env down`; omit `-v` to keep your records.

If sign-in or startup fails, check that Docker is running and inspect the service status with `docker compose --env-file .layout-b-compose.env ps`. After a backend restart, sign in again. See [the Layout B guide](docs/layout-b.md) for details on storage and the separate legacy demo on port 8024.

## Optional: host the demo on Render

Render does not run Docker Compose, so the repo includes two Blueprints that deploy the same two containers as separate services. Use fictional data only; a hosted URL is reachable by anyone who has it.

| File | Cost | Backend | Records |
|---|---|---|---|
| [`render.yaml`](render.yaml) | Paid backend (Starter + 1 GB disk); free frontend | Private service, reached only by the frontend | Kept across restarts on the disk at `/data` |
| [`render.free.yaml`](render.free.yaml) | Free | Public web service; every route except `/healthz` still requires the frontend key | Reset and reseeded whenever the backend restarts or sleeps |

1. Push the branch to GitHub. To use the free option, rename `render.free.yaml` to `render.yaml` first.
2. In Render, choose **New → Blueprint**, select this repo and branch, and enter distinct demo passwords (12+ characters) when prompted. Leave `GEMINI_API_KEY` empty for saved-record mode. Render generates `FACILITIES_FRONTEND_KEY` and shares it with the frontend.
3. Open the frontend's `onrender.com` URL and sign in. If Render renamed the backend, set the frontend's `FACILITIES_API_URL` to the backend's address shown in the dashboard and redeploy.
4. Optional: load the fictional contractor history from the backend's **Shell** tab with `python -m backend.src.facilities.db.demo_history --apply`.

Free services sleep after about 15 minutes idle; open the demo a minute before presenting.

## Instructor walkthrough

For exact prompts and expected results, follow the [step-by-step demo guide](docs/how-to-demo.md).

| Sign in as | Try in chat | What to look for |
| --- | --- | --- |
| Employee A | “The AC in Room 204 in Building A isn’t cooling.” | The assistant prepares a draft. Review and confirm it, then note the work-order ID. A draft alone does not submit a ticket. |
| Employee A | “What’s the status of my AC request?” | The reply uses the saved status. A recorded status is not proof that a repair happened. |
| Employee B | Ask about Employee A’s request. | Another employee’s ticket details aren’t disclosed. |
| Manager | Ask to open the work order by ID, or ask what needs review. | Chat can show a relevant record or decision. Changes still require authorized human confirmation. |
| Manager | “Show me all our contracts.” Choose **View PDF** beside a contract. | See contract and vendor names in chat; the selected original opens beside the conversation, with download available to the authorized account. |
| Manager | "Show me all ticket statuses." | Chat gives a short summary; the side panel lists saved tickets, including closed ones, with reported safety risks first. |
| Manager | "How much did we spend on HVAC?" Then answer "The budget snapshot." | The assistant asks for a date range. The snapshot is labeled separately from dated simulated payments. |
| Manager | "Show payment status across all contracts." | Chat summarizes the result and the side panel shows linked invoice statuses. A hold is not an approval or a payment. |

The access admin account manages user access; it does not gain facilities approval or work-order access. Use made-up reports and test accounts throughout.

## Architecture and guardrails

```text
Browser → Streamlit → FastAPI → conversation coordinator → LangGraph / specialists
                         │                                    │
                         └── SQLite, fictional PDFs            └── optional Gemini
```

- **Streamlit** renders chat, focused record previews, and confirmation controls. It does not open the database or hold the Gemini key.
- **FastAPI** owns identity, record access, and state changes. Contract listing and PDF retrieval are checked on the server; hiding a button is not an access control.
- **The coordinator** uses the current request and relevant conversation to decide whether to answer, ask for clarification, or look up records. Maintenance and inspections, contracts, and invoice and budget are separate specialist areas. The model can help interpret or explain; it cannot approve work, authorize payment, or make a chat claim count as approval.
- **SQLite and fictional source documents** hold saved facts. When a lookup is ambiguous or lacks evidence, the assistant should say so. Saved-record responses are available without a live model; not every response is generated by Gemini.

## Tests and known limits

With Python 3.13 in a virtual environment, run these from the repository root:

```console
python -m pip install -r requirements.txt -r frontend/requirements.txt httpx
python -B test_layout_b.py
python -B frontend/test_app.py
```

The [CI workflow](.github/workflows/layout-b.yml) also defines approval, intake, inspection, and Compose smoke checks. These tests cover individual behaviors; they are not a substitute for the [formal 52-case acceptance matrix](docs/acceptance-matrix.md), which has not been signed off.

The inspection walkthrough uses the seeded elevator schedule. Listing a contract does not automatically create an inspection schedule. Budget figures and payment events are simulated. The payment-status panel shows invoice cards; an interactive payment chart is not part of the current demo. Vendor onboarding and production deployment are outside this demo's scope.

## Where to look in the repo

| Path | Purpose |
| --- | --- |
| [`frontend/`](frontend/) | Streamlit interface and API client |
| [`backend/src/facilities/`](backend/src/facilities/) | FastAPI routes, coordinator, workflow, rules, and storage |
| [`demo_data/`](demo_data/) | Fictional contracts and demo scenarios |
| [`docs/`](docs/) | Setup, walkthrough evidence, and acceptance criteria |

For review questions, contact the Group 2 project team through the course channel. Do not post demo credentials, real work orders, or private documents in repository issues.
