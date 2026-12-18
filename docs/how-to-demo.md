# How to run and demonstrate the Facilities Assistant

## Using the assistant takes one conversation

**Sign in, ask in your own words, and respond if the assistant needs another detail.** No forms or special commands are needed to start.

- **Employee:** "The AC in Room 204 isn't cooling" or "What's happening with my request?"
- **Manager:** "What needs my attention first?" or "Show me payment status for the HVAC contract."

Your account determines what you can see and do. The assistant can open the relevant ticket, PDF, or invoice details beside the conversation. Review and confirm before submitting a ticket or making an authorized decision.

## Optional instructor walkthrough

Use the steps below to start the local app and test both roles with fictional records. You don't need a Gemini key, and you don't need to approve work or simulate a payment.

## 1. Start the demo

1. Open the repository on the `manual-build` branch. For a first-time setup, follow the [README quick start](../README.md#quick-start) to configure private demo passwords and the service key. Do not share either env file. This guide contains no passwords.
2. Start Docker Desktop. From the repository root run:

   ```console
   docker compose --env-file .layout-b-compose.env up --build -d --wait
   ```

3. Open [the local chat demo](http://127.0.0.1:8501). Use the passwords you configured, not any credentials from another installation.

## 2. Employee: report and track an issue

1. Sign in as `employee-a` and type: **The AC in Room 204 in Building A isn't cooling.**
2. Review the draft in chat. If it asks for missing information, answer in chat. Confirm that the building, room, and issue are correct.
3. Choose **Confirm and submit** and copy the work-order ID shown in chat. To stop without creating a ticket, choose **Discard draft** instead.
4. Ask **What is the status of work order [ID]?** Substitute the ID you copied. The reply should reflect the saved status, not promise that the repair is done.
5. Optional privacy check: choose **Sign out**, sign in as `employee-b`, and ask about the same ID. You should not see Employee A's record. No ticket ID? Ask about your own requests in chat instead.

## 3. Manager: find the same work order and supporting records

Sign out of the employee account and sign in as `manager`. Keep the ticket ID from Step 2 handy.

| Type in chat | Expect |
| --- | --- |
| **Show me all ticket statuses.** | A short chat summary and a ranked side panel with saved statuses, including closed tickets. Reported safety risks appear first. |
| **Open work order [ID].** | The employee's ticket opens beside chat. Ask **What decisions are available?** to see the proposed choices without saving one. If none are available at the current stage, no approval should be offered. |
| **Show me all our contracts.** | Contract and vendor names. Choose **View PDF** to preview the original beside chat. **Download original PDF** is available when permitted. |

Reading a record or viewing a proposed decision does not approve work. Keep the walkthrough read-only after the ticket submission; do not select a final approval or submit a decision just to show the screen.

## 4. Manager: check spending and payment status

| Type in chat | Expect |
| --- | --- |
| **How much did we spend on HVAC?** | A request for the date range, not a request to select one ticket. A supported date range checks recorded simulated payments. |
| **The budget snapshot.** | For the same HVAC question, the fictional budget snapshot shows **$1,200 in actuals** on the standard seed. It has no dated reporting period and is separate from the payment ledger. |
| **Provide me the finance status about our contract payment.** Then **Cedar Peak Mechanical.** | If no contract is clear from context, chat first asks which contract or vendor. The standard HVAC example shows a linked invoice on hold. The details are in the side panel. |
| **Show payment status across all contracts.** | A short summary plus a side panel of the linked invoice statuses. A contract with no linked ledger invoice does not prove no payment occurred elsewhere. The current demo uses cards, not a payment chart. |

An approved invoice is not a paid invoice. Any payment shown as **Simulated paid** is local demo data, not a real transaction. Your existing demo volume may contain different records from the first-run seed.

## Troubleshooting and shutdown

| If you see | What to do |
| --- | --- |
| The page won't open | Start Docker Desktop, then run `docker compose --env-file .layout-b-compose.env ps` from the repo root. Check that both services are healthy and that you opened port 8501, not the legacy port 8024. |
| Sign-in no longer works after a restart | Refresh and sign in again. Changing a password in the seed env file won't reset an existing account in a persistent volume. |
| Gemini isn't configured or hits a limit | Continue with saved-record responses. The walkthrough does not require a live model. |
| The reply doesn't identify a ticket or contract | Give it the exact work-order ID or vendor name. Don't assume a result was verified unless the saved record is shown. |

Stop the services with `docker compose --env-file .layout-b-compose.env down`. Leave off `-v` to keep your demo records. See the [Layout B setup guide](layout-b.md) for storage and test-copy details.
