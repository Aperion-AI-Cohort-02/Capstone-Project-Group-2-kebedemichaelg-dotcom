# Capstone-Project-Group-2

Facilities Maintenance & Spend Assistant classroom demo. Run it locally with fictional data only. Some agents are rule-based stubs. The demo does not send vendor email or make payments. Do not expose this server on a shared network or the public internet.

## Set up on Windows (PowerShell)

Clone the classroom repo and open the `manual-build` branch:

```powershell
git clone --branch manual-build https://github.com/Aperion-AI-Cohort-02/Capstone-Project-Group-2-kebedemichaelg-dotcom.git
Set-Location Capstone-Project-Group-2-kebedemichaelg-dotcom
```

If you already have the repo, use `git switch manual-build` and `git pull --ff-only origin manual-build` from its root instead.

Create and activate a virtual environment, then install the dependencies. The pinned dependencies were taken from the Windows demo environment (Python 3.15.3).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

For email intake, create a local `.env` next to `app.py` with these keys:

```dotenv
GMAIL_ADDRESS=
GMAIL_APP_PASSWORD=
```

Fill them in privately with your own dedicated test Gmail address and its Google app password. Do not use a personal inbox, share the app password, or commit `.env`. You can skip this step for typed tickets. The inbox check reads the newest unread message and marks it as read.

## Run and test

```powershell
python -m uvicorn app:app --reload --port 8000
```

Open <http://127.0.0.1:8000>.

1. **Typed ticket:** Submit a fictional maintenance request, such as an HVAC issue in Room 204, with a new work-order ID.
2. **Email ticket:** Send a fictional plain-text request to the dedicated test inbox, leave it unread, then use **Check server inbox** and submit it from the demo page.
3. **Status:** Use **Check Ticket Status** for the work-order ID and check whether it is waiting for approval or finished.
4. **Approve and reject:** Use two different tickets that pause for manager approval. Approve one and reject the other, then check each ticket's status and recorded outcome.
