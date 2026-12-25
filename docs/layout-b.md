# Layout B local demo

Streamlit is the browser-facing service. FastAPI is the only service with SQLite, fictional source files, demo accounts, and optional Gemini credentials. Both services share a private frontend transport key; authorization still uses the backend-issued session and ticket ownership. The backend is not published to a host port in Compose. Use one backend worker for the in-memory demo sessions. A restart requires signing in again but does not erase records.

1. Copy `.env.example` to `.layout-b-backend.env` and add distinct demo account passwords (12+ characters). Leave Gmail disabled. An optional Gemini key goes in this backend file only.
2. Create an ignored `.layout-b-compose.env` with one line, `FACILITIES_FRONTEND_KEY=<a locally generated random secret of at least 24 characters>`. This key is only for the two services to recognize each other.
3. Start Docker Desktop. Run `docker compose --env-file .layout-b-compose.env up --build`. Open http://127.0.0.1:8501. The first run seeds the dedicated named volume. Repeat runs retain records. Keep the 8024 fallback separate. Do not use `down -v` unless intentionally deleting this isolated demo volume.
4. Follow the [instructor walkthrough](../README.md#instructor-walkthrough). Sign in as an employee and use chat to submit or track your own request. Sign in as a manager and ask chat for contracts, a specific work order, or decisions awaiting review. Select **View PDF** to open a contract beside chat. Only confirm a decision after checking the exact proposed action. No vendor sends or payments occur.

## Startup mode

The local Compose file explicitly selects `FACILITIES_RUNTIME_MODE=demo`. If you run the backend image or fictional seed command directly, set the same mode explicitly and point it at a dedicated fictional data store. The image does not seed by itself.

With no mode, an invalid mode, or `FACILITIES_RUNTIME_MODE=production`, Layout B stops before opening its data directory. This protects against accidental production use; it is not a production profile. Core sign-in, chat, and workflow features still need to be separated from demo controls before a production deployment is supported.

## Testing a database copy

With the fallback data intact, pick a NEW output directory:

```powershell
python -m backend.src.facilities.db.copy_demo .facilities-data/advisor-walkthrough .facilities-data/layout-b-copy
```

This backs up each SQLite database using its read-only connection. For a consistent cross-database snapshot do not perform ticket, approval or invoice writes during the copy. To run against the copy locally, set `FACILITIES_SPLIT_DATA_DIR` in the backend process; do not set it to an old demo directory. Do not mount the live 8024 data in the new containers.

## Reporting and limits

The dashboard uses backend counts and simulated invoice payments. Budget figures from `layout_b_budget.csv` are a separate fictional snapshot, checked against the hand-calculated values in `budget_expected.xlsx`; they are not a forecast derived from live operations. The six stored PDFs are browsable; adding one does not auto-enroll an inspection. The inspection schedule still covers the fictional elevator. The 52-case chat exercise is not formal workflow acceptance; frozen fixtures were not changed.
