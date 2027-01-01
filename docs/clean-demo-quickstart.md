# Clean classroom demo: Windows quick start

**Target: under 15 minutes from clean source to verified employee and manager sign-in. Earlier local timing was 4m28, not independent proof or proof of this newer patch.** Workstation prerequisites and optional HR verification are reported separately. Only fictional records and local test identities are supported. Do not connect Gmail or any employer system.

## Before the clock

- Have this review revision checked out in a **separate, clean folder**; use the exact revision the team identifies for distribution. Do not use a shared working folder or move anyone else's changes.
- Install and start Docker Desktop with Linux containers. The Compose file uses `env_file.format: raw` (Docker Compose v2.30 or newer). Check with `docker compose version`.
- Confirm localhost port 8501 is free. If not, pause; do not stop another person's app or service. Use the supplied port for a comparable run.
- For a true cold run, do not prebuild or pull this project's dependencies or images. Initial pulls and Python package downloads require connectivity. Record separately if platform installation, repository checkout, or pre-existing Docker images affected timing.

## Start the baseline

Run from the checkout root in PowerShell. Start the stopwatch **before** creating the files:

```powershell
$timer = [Diagnostics.Stopwatch]::StartNew()
$project = 'facilities-clean-review'
if ((Test-Path -LiteralPath '.layout-b-backend.env') -or (Test-Path -LiteralPath '.layout-b-compose.env')) {
    throw 'Use a clean checkout. The setup will not overwrite existing credentials.'
}
if (Test-Path -LiteralPath '.git') {
    git check-ignore -q -- .layout-b-backend.env
    if ($LASTEXITCODE -ne 0) { throw 'Backend env file is not ignored. Stop.' }
    git check-ignore -q -- .layout-b-compose.env
    if ($LASTEXITCODE -ne 0) { throw 'Compose env file is not ignored. Stop.' }
} else { Write-Host 'Isolated review copy; never upload its private env files.' }
Copy-Item -LiteralPath '.env.example' -Destination '.layout-b-backend.env'
```

1. Open **the local copy** `.layout-b-backend.env`. Fill in three distinct, random demo passwords for `FACILITIES_EMPLOYEE_A_PASSWORD`, `FACILITIES_EMPLOYEE_B_PASSWORD`, and `FACILITIES_MANAGER_PASSWORD` (each at least 12 characters). Keep them in your local password manager. Leave demo admin, second manager, and other optional account fields blank for the baseline. For the one-file classroom setup, add FACILITIES_CLASSROOM_SQLITE=/data/classroom.sqlite to this backend env file. Use a fresh project volume; do not reuse split-mode databases. Set `FACILITIES_GEMINI_DEMO=0`, `FACILITIES_ADVISOR_CHAT_GEMINI=0`, and leave `GEMINI_API_KEY` blank. No live model, tracing provider, real staff accounts, or email credentials are needed.
2. Open the terminal again. This creates a fresh internal service key without printing it and starts the two services:

```powershell
if (Test-Path -LiteralPath '.layout-b-compose.env') { throw 'Do not overwrite an existing service key.' }
$key = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
[IO.File]::WriteAllText((Join-Path (Get-Location).Path '.layout-b-compose.env'), "FACILITIES_FRONTEND_KEY=$key`n")
Remove-Variable key
docker compose --project-name $project --env-file .layout-b-compose.env config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Compose configuration failed. Do not start.' }
docker compose --project-name $project --env-file .layout-b-compose.env up --build -d --wait
if ($LASTEXITCODE -ne 0) { throw 'Compose startup failed.' }
$timer.Elapsed
```

3. Open [the local interface](http://127.0.0.1:8501). Backend startup seeds fictional contracts, budget and invoice examples, and a vendor proposal queue in this project's named volume. The API runs privately on the Compose network; the browser uses Streamlit at 8501. Do not publish the backend port.
4. Check employee, manager, and separation:
   - Sign in as **employee-a**. Report a fictional Room 204 issue, check the draft before confirming, and note the work-order ID. Ask for that saved status.
   - Sign out and sign in as **employee-b**. The first employee's work order must not be disclosed.
   - Sign out and sign in as **manager**. Open the saved ticket. Ask for the contracts and open one original PDF. Ask for invoice payment status and confirm the UI distinguishes a hold from simulated payment. Do not connect a real provider.
5. Record `$timer.Elapsed` after these checkpoints. Report start, service healthy, successful employee and manager evidence, completion time, machine/OS/Compose version, cache state, and any setup problems. Capture no passwords, codes, tokens, or environment output.

## Optional add-on: fictional staff access

The HR/admin workflow is under review; do not count it as verified until an independent run succeeds. This uses no live HR system and is separate from facilities approval. In a **fresh isolated demo volume** with the optional env admin and HR usernames not seeded, run these individually in an interactive terminal. The offline bootstrap prompts for each password without echo. Choose distinct local passwords of 15+ characters.

```powershell
docker compose --project-name $project --env-file .layout-b-compose.env exec backend python -m backend.src.facilities.db.initialize_admin --database /data/user-access.sqlite --username review-admin --role admin
docker compose --project-name $project --env-file .layout-b-compose.env exec backend python -m backend.src.facilities.db.initialize_admin --database /data/user-access.sqlite --username review-hr --role hr
```

- Manager: use **Staff access requests** to request onboarding for a new fictional username with a written reason.
- HR reviewer: review the request and confirm. The account must not become active at this point.
- Administrator: execute the approved request. The one-time setup code is shown to the authorized reviewer; nothing is emailed. Transfer the code only to the verified fictional account participant, privately. Enter it via **Activate staff account**, choose a new password, then sign in as the new employee. Never screenshot, record, or paste the code in chat.
- Negative checks: manager cannot approve HR or admin decisions; HR and access admin do not gain authority over facilities approvals. Log only pass/fail and request ID. Time this add-on separately from the baseline.

## If something fails

Use `docker compose --project-name $project --env-file .layout-b-compose.env ps`; consult local service logs only when needed and remove sensitive values before sharing. A healthy startup is not a successful demonstration: verify seed records and real role behavior in the UI. Do not print resolved Compose config, container environments, or local env files. Stop only this specific project:

```powershell
docker compose --project-name $project --env-file .layout-b-compose.env down
```

Leave off `-v` to preserve the isolated volume. For a repeat clean run use a new project name after checking the port, rather than deleting evidence or touching a shared volume. Record cold and warm timings separately. Passing this smoke test is not the 52-case acceptance suite or a production signoff.

## December 31, 2026: isolated integrated candidate
- Previous frozen application fingerprint: 299c564f005d4f8541b10702570e987a785a581168be76e01b845665d6119c9a. Local no-cache --pull Docker setup and real Streamlit-to-API demonstration: 4 minutes 28 seconds on Michael's Windows PC (existing base cache possible; new project volume). This is not independent fresh-host or hosted proof.
- Current application fingerprint: 7be12e467f2097c1c67ff5b9ad3facdc8fc4010dbd41c7425dd537166f4b286f. Only two product safety fixes after the cold snapshot: related water-leak indicators at the same building/asset/category, and suspicious changes to vendor contact details. No live data, network activity, vendor delivery, payment, migration, GitHub or deployment.
- Public DEV rerun: #4 pass (deduplicated exact replay, held related report), #5 partial (one actionable work order and private association, correctly refused unverified contract approval; authorized dispatch and active notice fan-out not proven in this exact case), #7 pass (unresolved cannot close, verified resolution and recurrence), #18 partial (suspicious message held; trusted contacts, ticket, outbox and ledger unchanged; independent payment-reference register absent).
- Four post-patch suites passed: focused guards, ticket reliability, offline intake, integrated Layout B classroom mode. The narrow audit-integrity and staff-access reruns passed 2/2; separate network-disabled outbox test passed eight simulated actions, including restart and duplicate protection. Previous one-file tests (7/7), staff access (73/73), frontend (49/49) and cold demo belong to their recorded original snapshot.
- Formal gate: 52 NOT_RUN. The 13 reviewer-reserved inputs are untouched. The 39-case public DEV sweep is separate from formal acceptance. No acceptance percentage.

For the opt-in single-database classroom rehearsal only, set FACILITIES_CLASSROOM_SQLITE=/data/classroom.sqlite in the backend env, and use --database /data/classroom.sqlite for the optional account bootstrap. The default split-file mode is unchanged. Use a fresh fictional project volume. To reproduce the earlier clean timing, record it from setup to role checks, and use docker compose build --no-cache --pull before up --wait. New timing is needed for the patched fingerprint.

## Exact-clause build demo evidence
- Application 60287ae27183bc6a7d11b7092cd0547193d854450d22c34ffa560a9ac1a9946c: cold Docker build and actual employee/manager UI smoke took 137.85 seconds (2m18) with a new fictional volume. The test script then had a shell quoting error during the database check; this was a test-command problem, not an app failure. The same volume was restarted; the separate DB and actual scheduling-screen follow-up passed in 37.18 seconds. One SQLite file, 70 tables, integrity OK and zero foreign-key violations. Correct 90-day HVAC clause, privacy, no real payment or external booking. See final-clean-combined.json and its source logs.
- A new person has not independently run the guide. This timing belongs only to the exact-clause application fingerprint above.