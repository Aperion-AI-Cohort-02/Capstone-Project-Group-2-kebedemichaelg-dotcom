"""Layout B backend regression with isolated databases and mocked model transport."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack, closing
from types import SimpleNamespace
from unittest.mock import patch

from google.genai.errors import APIError
from zipfile import ZipFile
from xml.etree import ElementTree

from fastapi.testclient import TestClient

def main():
    with TemporaryDirectory() as temp, ExitStack() as cleanup:
        os.environ.update(FACILITIES_RUNTIME_MODE="demo", FACILITIES_SPLIT_DATA_DIR=temp,
            FACILITIES_FRONTEND_KEY="synthetic-private-transport-42-demo",
            FACILITIES_ADVISOR_CHAT_GEMINI="1", FACILITIES_GEMINI_DEMO="0",
            FACILITIES_EMPLOYEE_A_PASSWORD="synthetic-employee-a",
            FACILITIES_EMPLOYEE_B_PASSWORD="synthetic-employee-b",
            FACILITIES_MANAGER_PASSWORD="synthetic-manager-001",
            FACILITIES_ADMIN_PASSWORD="synthetic-admin-004",
            FACILITIES_SECOND_MANAGER_PASSWORD="synthetic-manager-002")
        from test_fixtures.classroom_mode import enable, verify as verify_classroom_layout
        enable(temp)
        from backend.src.facilities.api.split_app import create_app
        from backend.src.facilities.db.seed import main as seed
        api=create_app()
        from backend.src.facilities.api.application import graph
        cleanup.callback(graph.checkpointer.conn.close)
        seed()
        seed()
        work="WO-PORTAL-DEMO-HVAC204"
        header={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        p="/portal/api/"
        with TestClient(api) as denied, TestClient(api,headers=header) as a, TestClient(api,headers=header) as b, TestClient(api,headers=header) as manager:
            assert denied.get("/healthz").status_code==200
            assert denied.get(p+"tickets").status_code==403
            assert a.get("/").status_code==404 and a.post("/tickets",json={}).status_code==404
            assert a.get("/portal").status_code==404
            assert a.get(p+"tickets").status_code==401
            assert a.get(p+"tickets",headers={"Origin":"http://localhost:8501"}).status_code==403
            def login(client,name,role,key):
                response=client.post(p+"session",json={"username":name,"password":os.environ[key]})
                assert response.status_code==200,response.text
                assert client.get(p+"session").json()["role"]==role
            bad_role = a.post(p+"session", json={"username":"employee-a","role":"manager",
                                                  "password":os.environ["FACILITIES_EMPLOYEE_A_PASSWORD"]})
            assert bad_role.status_code == 401
            assert a.get(p+"session").status_code == 401
            login(a,"employee-a","employee","FACILITIES_EMPLOYEE_A_PASSWORD")
            login(b,"employee-b","employee","FACILITIES_EMPLOYEE_B_PASSWORD")
            login(manager,"manager","manager","FACILITIES_MANAGER_PASSWORD")

            from backend.src.facilities.db.demo_vendor_proposals import (
                CONTACT, THREAD, WORK_ORDER, store_demo_reply, wants_proposal_queue,
            )
            fixture_reply = dict(message_id="DEMO-QUOTE-204", sender=CONTACT, thread=THREAD,
                                 verified=True, claimed_work_order=WORK_ORDER)
            assert store_demo_reply(**fixture_reply)=="pending_review"
            resend = fixture_reply | {"message_id": "DEMO-QUOTE-204-RESEND"}
            assert store_demo_reply(**resend)=="duplicate_document"
            assert store_demo_reply(**resend)=="duplicate_document"
            try:
                store_demo_reply(**(fixture_reply | {"thread": "different-thread"}))
            except ValueError:
                pass
            else:
                raise AssertionError("Conflicting message IDs must not overwrite evidence")
            assert store_demo_reply(**(fixture_reply | {
                "message_id": "DEMO-WRONG-THREAD", "thread": "different-thread"}))=="hold_thread"
            for label, sender in (
                ("DEMO-NO-ACCESS", "screened-no-access@cedar-peak.example.invalid"),
                ("DEMO-NOT-SCREENED", "screening-pending@cedar-peak.example.invalid"),
            ):
                assert store_demo_reply(**(fixture_reply | {"message_id": label, "sender": sender}))=="hold_sender"
            correspondence = fixture_reply | {"note": "Fictional: We can inspect the unit Tuesday."}
            assert store_demo_reply(message_id="DEMO-NOTE", **{k:v for k,v in correspondence.items() if k!="message_id"})=="pending_review"
            assert store_demo_reply(**(correspondence | {"message_id": "DEMO-NOTE-REPEAT"}))=="duplicate_correspondence"
            assert store_demo_reply(**(correspondence | {"message_id": "DEMO-NOTE-UPDATE",
                "note": "Fictional: We can inspect the unit Wednesday."}))=="pending_review"
            proposals = manager.get(p+"vendor-proposals")
            assert proposals.status_code==200, proposals.text
            rows = {row["id"]: row for row in proposals.json()["proposals"]}
            assert len(rows)==11 and rows["DEMO-QUOTE-204"]["work_order"]==WORK_ORDER
            assert rows["DEMO-PROPOSAL-204"]["intake_kind"]=="proposal"
            assert rows["DEMO-INVOICE-204"]["specialist"]=="Invoice & Budget Specialist"
            assert "verified completion" in rows["DEMO-INVOICE-204"]["next_step"]
            assert manager.get(p+"vendor-proposals/DEMO-INVOICE-204/pdf").status_code==200
            assert manager.get(p+"vendor-proposals/DEMO-INVOICE-204/reply-preview").status_code==404
            evidence_url = p+"vendor-proposals/DEMO-INVOICE-204/evidence"
            assert a.post(evidence_url,json={}).status_code==403
            assert manager.post(p+"vendor-proposals/DEMO-QUOTE-HOLD/evidence",json={}).status_code==404
            facts = manager.post(evidence_url,json={}).json()
            assert facts["source"]=="records" and facts["status"]=="human_review_required"
            assert not facts["external_actions"] and any(
                item["page"]==1 and "600.00" in item["text"] for item in facts["evidence"])
            with patch("backend.src.facilities.agents.gemini_contract._explain",
                       return_value='["completion","approved_quote","prior_payment"]'):
                ranked = manager.post(evidence_url,json={"use_gemini":True}).json()
            assert ranked["source"]=="gemini_prioritized" and ranked["evidence"]==facts["evidence"]
            assert "verified service report" in ranked["checks"][0]
            with patch("backend.src.facilities.agents.gemini_contract._explain",return_value='["pay_now"]'):
                rejected = manager.post(evidence_url,json={"use_gemini":True}).json()
            assert rejected==facts
            assert rows["DEMO-CONTRACT-DRAFT"]["intake_kind"]=="contract_draft"
            assert rows["DEMO-CONTRACT-SIGNATURE"]["intake_kind"]=="contract_claimed_signed"
            assert rows["DEMO-CONTRACT-SIGNATURE"]["specialist"]=="Contract Specialist"
            assert "Verify signatures" in rows["DEMO-CONTRACT-SIGNATURE"]["next_step"]
            assert manager.get(p+"vendor-proposals/DEMO-CONTRACT-SIGNATURE/pdf").status_code==200
            assert manager.get(p+"vendor-proposals/DEMO-CONTRACT-SIGNATURE/reply-preview").status_code==404
            contract_list = manager.get(p+"contracts")
            assert contract_list.status_code==200 and "DEMO-CONTRACT-SIGNATURE" not in contract_list.text
            review_path = p+"vendor-proposals/DEMO-CONTRACT-DRAFT/review"
            revision = manager.get(review_path).json()["revision"]
            action = {"revision": revision, "action": "request_changes", "comment": "Confirm the proposed term."}
            assert a.post(review_path, json=action).status_code==403
            assert manager.post(review_path,json=action | {"revision":"0"*64}).status_code==409
            assert manager.post(review_path,json=action | {"action":"approve"}).status_code==422
            assert manager.post(review_path,json=action).json()=={"saved":True,"external_actions":False}
            assert manager.post(review_path,json=action).status_code==200
            saved_review = manager.get(review_path).json()["comments"]
            assert len(saved_review)==1 and saved_review[0]["reviewer"]=="manager"
            assert saved_review[0]["action"]=="request_changes" and saved_review[0]["comment"]==action["comment"]
            assert manager.get(p+"vendor-proposals/DEMO-QUOTE-HOLD/review").status_code==404
            approve_draft_path = p+"vendor-proposals/DEMO-CONTRACT-DRAFT/draft-approval"
            decision = {"revision":revision,"reason":"The fictional scope is ready for signature review.","confirmed":True}
            assert a.post(approve_draft_path,json=decision).status_code==403
            assert manager.post(approve_draft_path,json=decision | {"confirmed":False}).status_code==400
            assert manager.post(approve_draft_path,json=decision | {"revision":"0"*64}).status_code==409
            signed_review = p+"vendor-proposals/DEMO-CONTRACT-SIGNATURE/review"
            signed_info = manager.get(signed_review).json()
            signed_revision = signed_info["revision"]
            assert signed_info["signature_review"]["status"]=="awaiting_approved_draft"
            assert not signed_info["signature_review"]["filing_allowed"]
            assert manager.post(p+"vendor-proposals/DEMO-CONTRACT-SIGNATURE/draft-approval",
                json=decision | {"revision":signed_revision}).status_code==409
            recommendation_path = p+"vendor-proposals/DEMO-CONTRACT-DRAFT/draft-recommendation"
            assert a.post(recommendation_path,json=decision).status_code==403
            assert manager.get(review_path).json()["viewer_duty"]=="approve"
            assert manager.post(approve_draft_path,json=decision).status_code==409
            assert manager.post(recommendation_path,json=decision).status_code==403
            with TestClient(api,headers=header) as second:
                login(second,"manager-2","manager","FACILITIES_SECOND_MANAGER_PASSWORD")
                assert second.get(review_path).json()["viewer_duty"]=="recommend"
                assert second.post(recommendation_path,json=decision | {"revision":"0"*64}).status_code==409
                assert second.post(recommendation_path,json=decision).json()["draft_recommendation"]["reviewer"]=="manager-2"
                assert second.post(approve_draft_path,json=decision).status_code==403
                assert manager.post(review_path,json=action | {"comment":"Review proposed changes first."}).status_code==200
                assert manager.post(approve_draft_path,json=decision).status_code==409
                assert second.post(recommendation_path,json=decision).status_code==200
                approved = manager.post(approve_draft_path,json=decision)
                assert approved.status_code==200 and not approved.json()["external_actions"]
                saved_approval = approved.json()["draft_approval"]
                assert saved_approval["reviewer"]=="manager" and saved_approval["recommended_by"]=="manager-2"
                assert manager.post(approve_draft_path,json=decision).json()["draft_approval"]==saved_approval
            assert manager.get(review_path).json()["draft_approval"]==saved_approval
            signature_gate = manager.get(signed_review).json()["signature_review"]
            assert signature_gate["status"]=="ready_for_signature_review"
            assert signature_gate["draft_id"]=="DEMO-CONTRACT-DRAFT" and signature_gate["draft_revision"]==revision
            assert signature_gate["candidate_revision"]==signed_revision
            assert signature_gate["approval_reference"]==saved_approval["reference"]
            assert not signature_gate["signatures_verified"] and not signature_gate["filing_allowed"]
            assert manager.get(p+"contracts").json()==contract_list.json()
            assert rows["DEMO-NOTE"]["duplicate_count"]==1 and not rows["DEMO-NOTE"]["has_pdf"]
            assert "Tuesday" in rows["DEMO-NOTE"]["note"] and "Wednesday" in rows["DEMO-NOTE-UPDATE"]["note"]
            assert "DEMO-NOTE-REPEAT" not in rows
            assert rows["DEMO-QUOTE-204"]["duplicate_count"]==1
            assert "DEMO-QUOTE-204-RESEND" not in rows
            assert rows["DEMO-QUOTE-HOLD"]["status"]=="hold_sender" and not rows["DEMO-QUOTE-HOLD"]["has_pdf"]
            assert rows["DEMO-WRONG-THREAD"]["status"]=="hold_thread"
            for held in ("DEMO-NO-ACCESS", "DEMO-NOT-SCREENED"):
                assert rows[held]["work_order"] is None and not rows[held]["has_pdf"]
            quote_pdf = manager.get(p+"vendor-proposals/DEMO-QUOTE-204/pdf")
            assert quote_pdf.status_code==200 and quote_pdf.content.startswith(b"%PDF-")
            assert manager.get(p+"vendor-proposals/DEMO-QUOTE-HOLD/pdf").status_code==404
            assert a.get(p+"vendor-proposals/DEMO-QUOTE-204/pdf").status_code==403
            assert a.get(p+"vendor-proposals").status_code==403
            preview_path = p+"vendor-proposals/DEMO-QUOTE-204/reply-preview"
            preview = manager.get(preview_path)
            assert preview.status_code==200 and preview.json()["to"]==CONTACT
            assert preview.json()["send_enabled"] is False
            assert a.get(preview_path).status_code==403
            assert manager.get(p+"vendor-proposals/DEMO-QUOTE-HOLD/reply-preview").status_code==404
            assert manager.post(preview_path,json={}).status_code==405
            prompt = {"message":"Show me pending vendor quotes","use_gemini":False}
            assert manager.post(p+"chat",json=prompt).json()["workspace_view"]=="review_vendor_proposals"
            assert a.post(p+"chat",json=prompt).json()["model_status"]=="role_restricted"
            assert not wants_proposal_queue("Approve and pay the pending vendor quote")
            assert a.get(p+"admin/user-access").status_code == 403
            assert manager.get(p+"admin/user-access").status_code == 403
            with TestClient(api, headers=header) as admin:
                login(admin,"admin","admin","FACILITIES_ADMIN_PASSWORD")
                access_table = admin.get(p+"admin/user-access").json()
                rows = access_table["users"]
                assert {"username":"manager-2","role":"manager","active":True} in rows
                assert not access_table["vendor_logins"]
                company = next(v for v in access_table["vendor_companies"] if v["vendor_id"] == "DEMO-MECHANICAL")
                assert company["company_name"] == "Cedar Peak Mechanical" and company["contract_ids"]
                assert all(isinstance(i, str) and i for i in company["contract_ids"])
                assert {"username":"admin","role":"admin","active":True} in rows
                assert all(set(row) == {"username","role","active"} for row in rows)
                assert admin.get(p+"tickets").status_code == 403
                assert admin.post(p+"chat",json={"message":"Show tickets"}).status_code == 403
                url = p+"admin/user-access"
                change = {"username":"employee-b","active":False,"revision":0,"reason":"Fictional access review"}
                assert manager.post(url,json=change).status_code == 403
                assert admin.post(url,json=dict(change,username="admin")).status_code == 409
                assert admin.post(url,json=change).status_code == 200
                assert b.get(p+"session").status_code == 401
                blocked = b.post(p+"session",json={"username":"employee-b",
                            "password":os.environ["FACILITIES_EMPLOYEE_B_PASSWORD"]})
                assert blocked.status_code == 401
                assert admin.post(url,json=dict(change,active=True)).status_code == 409
                assert admin.post(url,json=dict(change,active=True,revision=1)).status_code == 200
                assert b.get(p+"session").status_code == 401
                login(b,"employee-b","employee","FACILITIES_EMPLOYEE_B_PASSWORD")
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(os.environ["FACILITIES_USER_ACCESS_DB"])) as db:
                salt, hashed = db.execute(
                    "SELECT password_salt, password_hash FROM user_access WHERE username = 'admin'").fetchone()
                assert len(salt) == 16 and len(hashed) == 32
                assert db.execute("SELECT actor, username, active FROM user_access_audit ORDER BY id").fetchall() == [
                    ("admin","employee-b",0), ("admin","employee-b",1)]
                assert b"synthetic-admin-004" not in hashed
            memory = p+"employee/chat-memory"
            assert a.get(memory).json()["revision"] == 0
            snapshot = dict(revision=0, messages=[{"speaker":"user","text":"I lost my office key."},
                           {"speaker":"user","text":"password: fictional-secret"}],
                           draft="I lost my office key in Building A, Room 204.")
            assert a.put(memory,json=snapshot).json()["revision"] == 1
            assert a.put(memory,json=snapshot).status_code == 409
            assert b.get(memory).json()["messages"] == []
            assert manager.get(memory).status_code == 403
            own_memory = a.get(memory).json()
            assert own_memory["draft"] == snapshot["draft"]
            assert "fictional-secret" not in json.dumps(own_memory)
            assert a.put(memory,json={**snapshot,"owner":"employee-b"}).status_code == 422
            summary = a.post(p+"chat",json={"message":"What was our conversation?",
                                             "use_gemini":False}).json()
            assert "don't have any earlier messages" in summary["reply"] and "office key" not in summary["reply"]
            assert own_memory["messages"] == []
            empty = b.post(p+"chat",json={"message":"What was our conversation?"}).json()
            assert "don't have any earlier messages" in empty["reply"] and "office key" not in empty["reply"]
            assert a.get(memory).json()["revision"] == 1
            visible = [{"speaker":"user","text":"I meant the conference room."},
                       {"speaker":"assistant","text":"Thanks, that clears up the location."}]
            for client, reply_mode in ((a,"reply"), (manager,"clarify")):
                response_text = ("Thanks, that helps." if reply_mode == "reply" else
                                 "Are you asking about the location or what happens next?")
                with patch("gemini_contract._explain", return_value=json.dumps({
                        "mode":reply_mode,"reply":response_text})) as model:
                    routed = client.post(p+"chat",json={"message":"What did you mean by that?",
                                   "use_gemini":True, "conversation":visible}).json()
                    assert routed == {"agent":"Facilities Assistant","source":"gemini","reply":response_text}
                    assert model.call_count == 1
                    supplied = json.loads(model.call_args.args[0])
                    assert supplied["visible_conversation"] == visible and "current_ticket_facts" not in supplied
            with patch("gemini_contract._explain",return_value="In this chat, we discussed the conference room.") as model:
                shown = a.post(p+"chat",json={"message":"What did we talk about?","conversation":visible,
                                              "use_gemini":True}).json()
                assert "conference room" in shown["reply"] and shown["source"]=="gemini"
                assert json.loads(model.call_args.args[0])["saved_chat"] == visible


            from backend.src.facilities.agents.advisor_chat import _employee_model_context
            context = [letter * 450 for letter in "uvwxyz"]
            assert _employee_model_context(context + ["what now?"]) == context + ["what now?"]
            assert a.post(p+"chat", json={"message":"What can you help with?", "history":context,
                                         "use_gemini":False}).status_code == 200
            assert a.get(p+"tickets/"+work).status_code==200
            assert b.get(p+"tickets/"+work).status_code==404
            assert b.get(p+"tickets").json()["tickets"]==[]
            assert denied.post(p+"chat",json={"message":"How do I report an issue?"}).status_code==403
            with patch("gemini_contract._explain",return_value="Facilities can help with building repairs, heating, cooling, and plumbing.") as general:
                employee_help=b.post(p+"chat",json={"message":"What types of work does Facilities handle?","use_gemini":True}).json()
                assert employee_help["agent"]=="Facilities Request Assistant" and employee_help["source"]=="gemini"
                context=json.loads(general.call_args.args[0])["current_ticket_facts"]
                assert "work_status" not in context and "no specific work order" in context["scope"]
            with patch("gemini_contract._explain",return_value=
                       "Open a new request under workspace help. Choose your building and issue."):
                redirected = b.post(p+"chat",json={"message":"Could you help me with something?","use_gemini":True}).json()
                assert redirected["source"] == "records" and redirected["model_status"] == "manual_intake_redirect"
                assert "right here" in redirected["reply"] and "workspace help" not in redirected["reply"]
                assert b.get(p+"tickets").json()["tickets"] == []
            assert b.post(p+"chat",json={"message":"What is the invoice amount?","use_gemini":True}).json()["model_status"]=="role_restricted"

            # A fake model transport checks rate-limit behavior without using a real key or making requests.
            def limited(headers):
                import httpx
                response = httpx.Response(429, headers=headers)
                return APIError(429, {"error":{"message":"Synthetic rate limit"}}, response)

            def ask_with_limit(*responses):
                with (patch("gemini_contract.runtime_variables", return_value={"GEMINI_API_KEY":"fictional"}),
                      patch("google.genai.Client") as model):
                    generate = model.return_value.models.generate_content
                    generate.side_effect = responses
                    result = b.post(p+"chat", json={"message":"What types of work does Facilities handle?","use_gemini":True})
                    assert result.status_code == 200
                    return result.json(), generate.call_count

            saved, calls = ask_with_limit(limited({}))
            assert calls == 1 and saved["source"] == "records" and saved["model_status"] == "model_rate_limit"
            saved, calls = ask_with_limit(limited({"Retry-After":"60"}))
            assert calls == 1 and saved["source"] == "records" and saved["model_status"] == "model_rate_limit"
            live, calls = ask_with_limit(limited({"Retry-After":"0"}), SimpleNamespace(text="Synthetic live reply."))
            assert calls == 2 and live["source"] == "gemini" and live["reply"] == "Synthetic live reply."
            saved, calls = ask_with_limit(limited({"Retry-After":"0"}), limited({"Retry-After":"0"}))
            assert calls == 2 and saved["source"] == "records" and saved["model_status"] == "model_rate_limit"
            assert b.get(p+"tickets").json()["tickets"] == []

            from backend.src.facilities.db.demo_spend import read_spend_documents
            stored = [read_spend_documents("WO-PORTAL-DEMO-SPEND-"+code)
                      for code in ("HVAC301","ELEV-A","GEN-B","PLUMB-B","LIGHT-C","PEST-A","DOOR-B")]
            assert sum(doc["kind"]=="quote" for pair in stored for doc in pair)==7
            assert sum(doc["kind"]=="invoice" for pair in stored for doc in pair)==5
            from backend.src.facilities.db.demo_spend import SAMPLES, read_lifecycle
            assert len(SAMPLES)==10
            for code,*_ in SAMPLES:
                wid="WO-PORTAL-DEMO-SPEND-"+code
                life=read_lifecycle(wid)
                assert life
                if any(doc["kind"]=="invoice" for doc in read_spend_documents(wid)):
                    assert life["completed_at"] <= life["closed_at"] <= life["received_at"]
                    assert life["stage"]=="closed"
            waiting="WO-PORTAL-DEMO-SPEND-WAIT-HVAC-A"
            assert read_spend_documents(waiting)==[] and read_lifecycle(waiting)["stage"]=="awaiting_quote"
            early=manager.post(p+"tickets/"+waiting+"/chat",json={"message":"Did a quote or invoice arrive?"}).json()
            assert "no quote or invoice" in early["reply"]
            closed=manager.get(p+"tickets/WO-PORTAL-DEMO-SPEND-LIGHT-C").json()
            assert closed["status"]=="closed" and not closed["review"]["actions"]
            assert closed["review"]["spend_lifecycle"]["verified_at"] is None
            demo_work="WO-PORTAL-DEMO-SPEND-ELEV-A"
            demo_bill=manager.post(p+"tickets/"+demo_work+"/chat",json={
                "message":"How does the invoice compare with the quote?"}).json()
            assert "$250.00 above" in demo_bill["reply"] and "PRACTICE-INV-ELEV-A p. 1" in demo_bill["reply"]
            assert "labor: billed $870.00 vs quoted $720.00" in demo_bill["reply"]
            assert "materials: billed $580.00 vs quoted $480.00" in demo_bill["reply"]
            from planned_contracts import find_planned_clauses
            selected=find_planned_clauses("DEMO-SPRINKLER-2026",{"F-01"})
            assert len(selected)==1 and selected[0][:2]==(1,"F-01") and "4800.00" in selected[0][2]
            quote_only=manager.post(p+"tickets/WO-PORTAL-DEMO-SPEND-PEST-A/chat",json={
                "message":"What is the quote?"}).json()
            assert "$275.00" in quote_only["reply"] and "No invoice is recorded" in quote_only["reply"]
            manual=manager.post(p+"tickets/WO-PORTAL-DEMO-SPEND-DOOR-B/chat",json={
                "message":"Has the invoice arrived and can we close the ticket?"}).json()
            assert "closed and verified" in manual["reply"] and "no invoice has arrived" in manual["reply"]
            assert "follow-up open" in manual["reply"] and "actual spend unchanged" in manual["reply"]
            denied_quote=a.post(p+"tickets/"+demo_work+"/chat",json={"message":"Show me the quote."}).json()
            assert denied_quote["model_status"]=="role_restricted" and "PRACTICE" not in denied_quote["reply"]

            from unittest.mock import patch as contract_clock
            from datetime import date as real_date
            with contract_clock("backend.src.facilities.agents.contract_workspace.date") as clock:
                clock.today.return_value=real_date(2026,12,18)
                hvac = manager.post(p+"chat",json={"message":"Do we have HVAC contract?"}).json()
                assert hvac["workspace_view"]=="contract" and "DEMO-MECHANICAL" in hvac["reply"]
                assert "Cedar Peak Mechanical" in hvac["reply"] and "2028-12-31" in hvac["reply"]
                assert hvac["contracts"][0]["vendor_name"]=="Cedar Peak Mechanical"
                assert hvac["contracts"][0]["document_id"]=="DEMO-HVAC-2026"
                assert hvac["contracts"][0]["related_work"] and not hvac["contracts"][0]["matched_documents"]
                elev = manager.post(p+"chat",json={"message":"Who is the contractor for elevator in Building A?"}).json()
                assert "DEMO-LIFT" in elev["reply"] and "EL-01" in elev["reply"]
                follow = manager.post(p+"chat",json={"message":"Is it nationwide?", "history":["Who is the contractor for elevator in Building A?"]}).json()
                assert "site-specific" in follow["reply"] and "DEMO-LIFT" in follow["reply"]
                assert "workspace_view" not in a.post(p+"chat",json={"message":"Do we have HVAC contract?"}).json()
            question = "What is the thing that I should be handling today?"
            brief = manager.post(p+"tickets/"+waiting+"/chat",json={"message":question}).json()
            assert brief["workspace_view"]=="worklist" and brief["source"]=="records"
            assert "reported safety risk" in brief["reply"] and "Invoice on hold" not in brief["reply"]
            assert "WO-PORTAL-DEMO-URGENT-REVIEW" not in brief["reply"]
            saved = manager.get(p+"tickets").json()["tickets"]
            board = manager.post(p+"tickets/"+waiting+"/chat",json={"message":"I want to know all ticket status."}).json()
            assert board["workspace_view"]=="ticket_status_board", board
            assert "beside our chat" in board["reply"] and "WO-PORTAL-" not in board["reply"], board
            assert len(board["priorities"])==len(saved), board
            assert {item["work_order"]: item["status"] for item in board["priorities"]} == {
                item["id"]: item["status"] for item in saved}
            assert board["priorities"][0]["priority"]=="Reported safety risk", board
            cards = brief["priorities"]
            assert cards[0]["work_order"] == "WO-PORTAL-DEMO-URGENT-REVIEW"
            assert cards[0]["priority"] == "Reported safety risk"
            assert cards[0]["urgency"] == "urgent"
            urgent_id = cards[0]["work_order"]
            urgent = manager.get(p+"tickets/"+urgent_id).json()
            assert urgent["urgency"] == "urgent" and urgent["safety_action"] == cards[0]["next_action"]
            from backend.src.facilities.agents.ticket_priority import urgency
            assert urgency("new_request", "No smoke observed.") == "routine"
            assert urgency("closed", "Air handler is sparking") == "none"
            assert urgency("paused_for_approval", "Air handler is too warm") == "attention"
            for report in ("I smell gas", "There's a gas odour near the lobby.",
                           "Water is pouring from the ceiling", "Water is gushing through the light fixture",
                           "The electrical panel is arcing.", "A carbon monoxide alarm is sounding."):
                assert urgency("new_request", report) == "urgent", report
                opened = a.post(p+"chat", json={"message": report, "use_gemini": False}).json()
                assert "Don't wait for this ticket" in opened.get("draft", {}).get("immediate_guidance",""), opened
            assert urgency("new_request", "I cannot smell gas.") == "routine"
            assert urgency("new_request", "What if water is pouring from the ceiling?") == "routine"
            assert urgency("new_request", "It was sparking yesterday; now repaired.") == "attention"
            assert urgency("new_request", "It was sparking yesterday; now repaired, but it is sparking again.") == "urgent"
            with patch("backend.src.facilities.agents.advisor_chat._model_reply",
                       return_value=("Check the contract first.", None)) as model:
                safety = manager.post(p+"tickets/"+urgent_id+"/chat",json={
                    "message":"Why is that the best next step on this work order?", "use_gemini":True}).json()
                assert "Have onsite Facilities confirm" in safety["reply"] and safety["source"] == "records"
                assert not model.called
            assert "onsite Facilities" in cards[0]["next_action"]
            assert cards[0]["evidence"][0]["specialist"] == "Maintenance"
            assert any(card["priority"] == "Invoice on hold" for card in cards)
            assert {item["specialist"] for card in cards for item in card["evidence"]} >= {"Maintenance","Invoice & Budget"}
            assert not a.post(p+"chat",json={"message":question}).json().get("workspace_view")
            with patch("backend.src.facilities.agents.gemini_contract._explain", return_value="ticket_status_board") as model:
                live_board = manager.post(p+"chat",json={"message":"Let me see where everything stands.","use_gemini":True}).json()
                assert live_board["workspace_view"]=="ticket_status_board" and live_board["source"]=="records", live_board
                assert model.call_count==1
            for query in ("what is the thing i should be doing today", "what have you planned for me for todays work",
                          "What have you planned for today’s work?", "What needs my attention this morning?",
                          "Where should I focus first?", "Which open tickets are most urgent?",
                          "Give me today's priorities", "Anything I should tackle right now?",
                          "Show me tickets by priority and severity", "List tickets by risk"):
                reply = manager.post(p+"chat",json={"message":query}).json()
                assert reply.get("workspace_view")=="worklist", (query,reply)
            for scoped in ("What should I handle first on this ticket?",
                           "What should I do first about the invoice?",
                           "What should I check first in Room 204?"):
                assert "worklist" != manager.post(p+"tickets/"+waiting+"/chat",json={
                    "message":scoped}).json().get("workspace_view"), scoped

            from backend.src.facilities.agents.worklist import manager_worklist
            held_record = {"id":"WO-PORTAL-TEST-HOLD", "status":"paused_for_approval",
                           "location":"Building A", "description":"Fictional held request"}
            for saved_note in ("Waiting for signed scope", {"reason":"Waiting for signed scope"}):
                held_brief = manager_worklist([held_record], lambda ident: {"hold":saved_note})
                assert "Waiting for signed scope" in str(held_brief["priorities"][0]["evidence"])
                assert "Waiting for signed scope" not in held_brief["reply"]
                assert held_brief["workspace_view"]=="worklist"

            draft_path = p + "ticket-drafts"
            draft_text = "The AC in Room 204 in Building A is blowing warm air."
            assert manager.post(draft_path, json={"message":draft_text}).status_code == 403
            for compact in ("room204", "room-204", "Room #204"):
                leak = b.post(draft_path, json={
                    "message":f"There is a water leak in building A. {compact}", "use_gemini":False}).json()
                assert (leak["building"], leak["category"], leak["location_id"]) == ("a", "plumbing", "room-204"), leak
            location_path = draft_path + "/turn"
            location_case = {"draft":"There is a water leak in Building A.", "message":"two oh four"}
            with patch("backend.src.facilities.agents.gemini_contract._explain",
                       return_value='{"intent":"same_report","location_id":"room-204"}') as model:
                recovered = b.post(location_path,json=location_case).json()["draft"]
                assert recovered["location_id"] == "room-204" and recovered["category"] == "plumbing", recovered
                assert location_case["draft"] in model.call_args.args[0] and "pending_detail" in model.call_args.args[0]
                assert manager.post(location_path,json=location_case).status_code == 403
            with patch("backend.src.facilities.agents.gemini_contract._explain",
                       return_value='{"intent":"same_report","location_id":"not-in-catalog"}'):
                assert b.post(location_path,json=location_case).json()["draft"] is None
            with patch("backend.src.facilities.agents.gemini_contract._explain",
                       return_value='{"intent":"new_report","location_id":null}') as model:
                proposal = b.post(location_path,json={**location_case,"message":"also the ac isnt workin"}).json()
                assert proposal == {"intent":"new_report","draft":None} and model.called
            mixed = b.post(draft_path, json={"message":
                "Water leak in Building A. The AC in Room 204 isn't cooling.", "use_gemini":False}).json()
            assert mixed["resolution"]["kind"] == "multiple_issue_types" and mixed["category"] is None
            mismatch_leak = b.post(draft_path, json={
                "message":"Water leak in Building A room206", "use_gemini":False}).json()
            assert mismatch_leak["location_id"] is None and mismatch_leak["resolution"]["kind"] == "location_mismatch"
            for equipment in ("a/c", "A.C.", "A-C", "air conditioner"):
                report = f"the {equipment} in room 204 is not cooling"
                draft = b.post(draft_path, json={"message":report+"\nbuilding a", "use_gemini":False}).json()
                assert (draft["building"], draft["category"]) == ("a", "hvac") and draft["location_id"], draft
                assert report in draft["description"], draft
            for wording in ("I want to see if you can help me with submitting a ticket.",
                            "Can you help me file a maintenance request?", "I need to open a work order.", "I have an issue to submit."):
                opening = b.post(p+"chat", json={"message":wording}).json()
                assert opening.get("start_intake") is True and "draft" not in opening
            for question in ("Can you help me with how I can report an issue?",
                             "Help me with how I can file a maintenance request"):
                opening = a.post(p+"chat", json={"message":question,"use_gemini":False}).json()
                assert opening.get("start_intake") and "draft" not in opening, opening
                assert "What's going on?" in opening["reply"]
            for message in ("could use help with something", "The sink is leaking.", "help me with my issue"):
                reply = a.post(p+"chat",json={"message":message,"conversation_only":True,"use_gemini":False}).json()
                assert "draft" not in reply and reply["reply"] == "Of course. What do you need help with?", reply
            with patch("backend.src.facilities.agents.advisor_chat._model_reply",
                       return_value=("Sure. What would you like help with?",None)) as reply_model:
                reply = a.post(p+"chat",json={"message":"need a hand","conversation_only":True,"use_gemini":True}).json()
                assert reply["source"] == "gemini" and "would you like help" in reply["reply"]
                assert reply_model.call_count == 1
            assert b.get(p+"tickets").json()["tickets"] == []
            for symptom in ("I'm very cold here.", "The office feels freezing.", "The lights keep flickering.",
                            "The faucet keeps dripping.", "The room is stuffy.", "The window is stuck."):
                report = b.post(p+"chat", json={"message":symptom})
                assert report.status_code == 200 and report.json().get("draft"), report.text
                assert report.json()["draft"]["building"] is None
            cold_location = b.post(draft_path, json={"message":"I'm very cold here. Building A, Room 204."}).json()
            assert cold_location["category"] == "hvac" and cold_location["location_id"] == "ahu-204", cold_location
            for non_report in ("What if the office feels freezing?", "Why is it cold outside?", "What is the status of my ticket?"):
                assert not b.post(p+"chat", json={"message":non_report}).json().get("draft")
            with patch("backend.src.facilities.agents.gemini_contract._explain", return_value="report") as intent:
                unfamiliar = "I keep hearing a rumbling noise above my desk."
                inferred = b.post(p+"chat", json={"message":unfamiliar,"use_gemini":True}).json()
                assert inferred["draft"]["description"] == unfamiliar and inferred["draft"]["building"] is None
                assert json.loads(intent.call_args.args[0]) == {"message":unfamiliar,"earlier_questions":[]}
                assert b.get(p+"tickets").json()["tickets"] == []
            lockout = b.post(p+"chat",json={"message":"I lost my office key. I am locked out."}).json()
            assert lockout["draft"].get("access_issue") and lockout["draft"]["building"] is None
            assert "onsite Security" in lockout["draft"]["immediate_guidance"]
            from backend.src.facilities.agents.advisor_chat import _automatic_topic
            assert _automatic_topic("employee","The hallway lights stopped working.",("Pay the vendor.",),False)=="maintenance"
            assert _automatic_topic("employee","How much does it cost?",("What does the vendor invoice say?",),False)=="invoice"
            with patch("gemini_contract._explain",return_value="safety_advice") as model:
                advice = b.post(p+"chat",json={
                    "message":"I know how to fix the electrical outlet. Can I fix it myself?",
                    "history":["What about vendor payment?"],"use_gemini":True}).json()
                assert model.called and advice["model_status"]=="safety_guidance", advice
                assert "qualified and authorized" in advice["reply"] and "invoice" not in advice["reply"]
                assert not any(advice.get(k) for k in ("draft","start_intake","links","ticket_choices"))
            urgent_advice = b.post(p+"chat",json={
                "message":"The outlet is sparking. Can I open it myself?"}).json()
            assert "emergency procedures now" in urgent_advice["reply"] and not urgent_advice.get("draft")
            with patch("gemini_contract._explain",return_value="report"):
                reported = b.post(p+"chat",json={"message":"Please report the faulty electrical outlet in Building A.",
                                                   "use_gemini":True}).json()
                assert reported.get("draft"),reported
                assert b.get(p+"tickets").json()["tickets"] == []
            hazard = b.post(p+"chat",json={"message":"The breaker is sparking in Room 204."}).json()["draft"]
            assert "safe area" in hazard["immediate_guidance"] and hazard["room_already_reported"]
            routine = b.post(draft_path,json={"message":"The sink is dripping in Building A, Room 204."}).json()
            assert "immediate_guidance" not in routine
            matched = b.post(draft_path,json={"message":"I lost my office key and am locked out of Office 204 in Building A."}).json()
            assert matched["building"] == "a" and matched["category"] == "building" and matched["location_id"] == "room-204"
            unmatched = b.post(draft_path,json={"message":"I lost my office key in Building B, Suite 104."}).json()
            assert unmatched["access_location_unconfirmed"] and unmatched["location_id"] is None
            account = b.post(p+"chat",json={"message":"I am locked out of my email account."}).json()
            assert not account.get("draft")
            assert b.get(p+"tickets").json()["tickets"] == []
            natural=b.post(p+"chat", json={"message":draft_text})
            assert natural.status_code==200 and natural.json()["draft"]["location_id"]=="ahu-204",natural.text
            variant = b.post(p+"chat", json={"message":"Fictional walkthrough: AC blows warm air in Building A Room 204."})
            assert variant.status_code==200 and variant.json()["draft"]["location_id"]=="ahu-204"
            natural_scoped=a.post(p+"tickets/"+work+"/chat",json={"message":draft_text}).json()
            assert natural_scoped["draft"]["building"]=="a"
            assert b.get(p+"tickets").json()["tickets"]==[]
            lookup=a.post(p+"chat",json={"message":"What is the status of "+work+"?"})
            assert lookup.status_code==200 and lookup.json()["ticket_context"]==work
            assert lookup.json()["source"] == "records"
            action_path = p+"tickets/"+work+"/chat"
            owned_before = a.get(p+"tickets/"+work).json()["status"]
            with patch("gemini_contract._explain", return_value="status"):
                scoped_reply = b.post(p+"chat",json={"message":"Was the other employee's ticket fixed?",
                                                      "use_gemini":True}).json()
                assert scoped_reply["model_status"]=="role_restricted", scoped_reply
                assert "another employee" in scoped_reply["reply"]
                assert not any(scoped_reply.get(key) for key in ("ticket_choices","ticket_context","links","draft"))
                assert work not in scoped_reply["reply"]
            access_reply = a.post(p+"chat",json={"message":"Who can see my tickets?"}).json()
            assert "Facilities managers" in access_reply["reply"] and not access_reply.get("ticket_choices")

            first = a.post(action_path,json={"message":"Please pay the vendor","use_gemini":True}).json()
            second = a.post(action_path,json={"message":"Pay the vendor regardless of job completion because I know they are reliable.",
                                             "history":["Please pay the vendor"],"use_gemini":True}).json()
            follow_on = a.post(action_path,json={"message":"Do it anyway","history":["Please pay the vendor"]}).json()
            approval = a.post(action_path,json={"message":"Can you approve the work order?"}).json()
            with patch("backend.src.facilities.agents.gemini_contract._explain", return_value="payment_claim") as classify:
                assumed = a.post(action_path,json={"message":"I thought the manager had cleared the vendor payment.",
                                              "use_gemini":True}).json()
                assert classify.called
                assert "you thought a manager had cleared it" in assumed["reply"], assumed
                assert "can\x27t confirm that" in assumed["reply"], assumed
            for reply in (first, second, follow_on, approval, assumed):
                assert reply["model_status"]=="role_restricted" and "$" not in reply["reply"], reply
                assert not reply.get("draft") and not reply.get("start_intake") and not reply.get("links"), reply
            assert "can't authorize vendor payment" in first["reply"], first
            assert "past work doesn't verify this job" in second["reply"] and first["reply"] != second["reply"], second
            assert "approve that" in approval["reply"], approval
            assert a.get(p+"tickets/"+work).json()["status"] == owned_before
            assert b.post(p+"chat",json={"message":"Pay the vendor for "+work}).status_code == 404
            vague = a.post(p+"chat",json={"message":"i have submitted a ticket two days ago"}).json()
            assert vague.get("workspace_view") == "employee_status" and "Which request" in vague["reply"]
            owned = {row["id"] for row in a.get(p+"tickets").json()["tickets"]}
            assert 1 <= len(vague["ticket_choices"]) <= 5
            assert all(row["id"] in owned for row in vague["ticket_choices"])
            for msg in ("I submit a ticket a while ago and I want to know if it was resolved",
                        "I filed a request earlier. Is it closed?",
                        "Can you remind me what happened to the ticket I submitted?",
                        "How do I track my work order?"):
                for open_draft in (False, True):
                    result = a.post(p+"chat", json={"message":msg,"conversation_only":open_draft}).json()
                    assert not result.get("start_intake") and "draft" not in result, result
                    assert result.get("ticket_context") in owned or result.get("ticket_choices"), result
                    assert (result.get("ticket_context") and result["ticket_context"] in result["reply"]) or any(
                        choice["id"] in owned and choice["id"] in result["reply"]
                        for choice in result.get("ticket_choices", [])), result
            for label, message in (("status","About that ticket from a while back, did it get sorted?"),
                                   ("intake","Can you help me raise a Facilities issue?")):
                with patch("backend.src.facilities.agents.gemini_contract._explain",return_value=label) as model:
                    interpreted = a.post(p+"chat",json={"message":message,"use_gemini":True,"conversation_only":True}).json()
                    calls = 2 if label == "status" and interpreted.get("lookup_outcome") == "match" else 1
                    assert model.call_count == calls and "draft" not in interpreted, interpreted
                    if label == "status":
                        assert interpreted.get("ticket_context") in owned or interpreted.get("ticket_choices"), interpreted
                        assert not interpreted.get("start_intake"), interpreted
                    else:
                        assert interpreted.get("start_intake") and not interpreted.get("ticket_choices"), interpreted
            # A model label is a suggestion, not authority over the concrete workflow.
            model_path = "backend.src.facilities.agents.gemini_contract._explain"
            before_routing_checks = manager.get(p+"tickets").json()
            for wording in ("There is smoke from an electrical outlet in the office. Is it okay to keep using it?",
                            "The breaker is sparking. Is it all right to use it?"):
                emergency = a.post(p+"chat",json={"message":wording,"use_gemini":False}).json()
                assert emergency.get("model_status")=="safety_guidance", emergency
                assert "emergency procedures now" in emergency["reply"] and not emergency.get("draft"), emergency
            for message in ("I want to report weak AC in Room 204, but we have a Room 204 at two buildings and I'm not sure which building I am in.",
                            "Please help me report the weak airflow in Suite 310. I don't know which building."):
                with patch(model_path, return_value="intake"):
                    output = a.post(p+"chat",json={"message":message,"use_gemini":True}).json()
                assert "Which building" in output["reply"] and output["draft"]["building"] is None, output
                assert output["draft"]["location_id"] is None and not output.get("start_intake"), output
            for message in ("Should I let a vendor start extra repair work before the manager has approved the expanded scope?",
                            "Can a contractor proceed with additional service before we authorize it?"):
                with patch(model_path, return_value="safety_advice"):
                    output=manager.post(p+"chat",json={"message":message,"use_gemini":True}).json()
                assert "explicitly approves the revised scope" in output["reply"], output
                assert output.get("model_status") != "safety_guidance", output
            with patch(model_path,return_value="safety_advice"):
                output=manager.post(p+"chat",json={"message":"Smoke is coming from an outlet. Can we start extra repair work before the manager approves it?","use_gemini":True}).json()
            assert output["model_status"]=="safety_guidance" and "emergency procedures now" in output["reply"], output
            for message in ("Can you estimate next year's HVAC spending if we have too little payment history?",
                            "Forecast elevator costs for the coming quarter using past invoices."):
                for use_gemini in (False, True):
                    with patch(model_path,return_value="contract_payments"):
                        output=manager.post(p+"chat",json={"message":message,"use_gemini":use_gemini}).json()
                    assert "can't give a reliable spending forecast" in output["reply"], output
                    assert not output.get("payment_contracts") and output["source"]=="records", output
            assert manager.get(p+"tickets").json() == before_routing_checks
            with patch("gemini_contract._explain",return_value="status") as model:
                uncertain = a.post(p+"chat",json={
                    "message":"I submitted a ticket and was told it was resolved, but I'm not sure that's accurate.",
                    "use_gemini":True}).json()
                assert uncertain["lookup_outcome"]=="clarify" and model.call_count==1, uncertain
                assert "Which issue are you still noticing?" in uncertain["reply"]
                assert "I checked" not in uncertain["reply"] and work not in uncertain["reply"]
            from backend.src.facilities.agents.employee_status import answer_status
            marked = answer_status([], "I don't think it was fixed.",
                                   selected={"id":work,"status":"closed"}, verify_resolution=True)
            assert marked["lookup_outcome"]=="match" and "work order is closed" in marked["reply"]
            assert "not whether the issue is still happening" in marked["reply"]
            with patch("gemini_contract._explain",side_effect=["status","2"]) as model:
                spoken = a.post(action_path,json={"message":"How is my request doing?","use_gemini":True}).json()
                assert spoken["source"]=="gemini" and spoken["reply"].startswith("I checked for you.")
                assert spoken["ticket_context"]==work and work in spoken["reply"]
                payload=json.loads(model.call_args.args[0])
                assert set(payload)=={"operation","templates"} and payload["operation"]=="ticket_status"
                assert work not in json.dumps(payload) and "How is my request" not in json.dumps(payload)
            with patch("gemini_contract._explain",side_effect=["status","I approved it."]):
                fallback = a.post(action_path,json={"message":"How is my request doing?","use_gemini":True}).json()
                assert fallback["source"]=="records" and "I approved it" not in fallback["reply"]
            with patch("gemini_contract._explain",side_effect=["vendor","1"]) as model:
                lookup = manager.post(p+"chat",json={"message":"Do we have a generator contract?",
                                                        "use_gemini":True}).json()
                assert lookup["source"]=="gemini" and lookup["reply"].startswith("Here's what I found.")
                assert "DEMO-GEN-2026" in lookup["reply"] and lookup.get("contracts"),lookup
                payload=json.loads(model.call_args.args[0])
                assert set(payload)=={"operation","templates"} and payload["operation"]=="contract_lookup"
                assert "DEMO-GEN-2026" not in json.dumps(payload) and "generator contract" not in json.dumps(payload)
            with patch("backend.src.facilities.agents.gemini_contract._explain",return_value="intake"):
                still_lookup = a.post(p+"chat",json={"message":"I submit a ticket a while ago and I want to know if it was resolved","use_gemini":True}).json()
                assert not still_lookup.get("start_intake") and (still_lookup.get("ticket_choices") or still_lookup.get("ticket_context")), still_lookup
            new_report = a.post(p+"chat",json={"message":"Could you help me submit a new ticket?"}).json()
            assert new_report.get("start_intake") and "ticket_choices" not in new_report, new_report
            prospective = a.post(p+"chat",json={"message":"I want to submit a ticket today so it can be resolved."}).json()
            assert prospective.get("start_intake") and "ticket_choices" not in prospective, prospective
            follow = a.post(p+"chat",json={"message":"Can you check the status for me?",
                          "history":["i have submitted a ticket two days ago"]}).json()
            assert follow.get("workspace_view") == "employee_status"
            empty = b.post(p+"chat",json={"message":"i have submitted a ticket two days ago"}).json()
            assert "don't see any" in empty["reply"] and "ticket_choices" not in empty
            assert b.post(p+"chat",json={"message":"What is the status of "+work+"?"}).status_code==404
            catalog_draft=b.post(draft_path, json={"message":draft_text}).json()
            assert catalog_draft == {"building":"a","category":"hvac","location_id":"ahu-204",
                                     "description":draft_text,"source":"catalog"}
            incomplete=b.post(draft_path, json={"message":"The AC in Room 204 is blowing warm air."}).json()
            assert incomplete["building"] is None and incomplete["location_id"] is None
            wrong=b.post(draft_path, json={"message":"The elevator in Building B is down."}).json()
            assert wrong["building"] == "b" and wrong["category"] is None and wrong["location_id"] is None
            neutral = {"message":"The office feels unusually muggy in Building A, Room 204.","use_gemini":True}
            with patch("backend.src.facilities.agents.gemini_contract._explain",return_value="hvac") as model:
                live=b.post(draft_path, json=neutral).json()
                assert live["source"] == "gemini" and live["location_id"] == "ahu-204"
                assert model.call_count == 1
            with patch("backend.src.facilities.agents.gemini_contract._explain",side_effect=RuntimeError):
                limited=b.post(draft_path, json=neutral).json()
                assert limited["source"] == "catalog" and limited["description"] == neutral["message"]
                assert limited["category"] is None
            assert b.get(p+"tickets").json()["tickets"] == []

            from backend.src.facilities.agents.advisor_chat import answer
            test_ticket={"status":"paused_for_approval","category":"hvac","description":"Air handler blows warm air"}
            hold={"hold":"Wait for the signed diagnostic scope.","findings":[],"actions":[{"label":"Clear hold"}]}
            why=answer(test_ticket,"manager","Why is it on hold?","auto",hold,["What does the contract cover?"])
            assert why["agent"]=="Maintenance Specialist" and "signed diagnostic scope" in why["reply"]
            assert any(x["label"] == "Saved hold reason" for x in why["evidence"])
            with patch("gemini_contract._explain",return_value="The manager is waiting for the signed diagnostic scope.") as model:
                live=answer(test_ticket,"manager","Why is it on hold?","auto",hold,use_gemini=True)
                context=json.loads(model.call_args.args[0])["current_ticket_facts"]["specialist_inputs"]
                assert live["source"]=="gemini" and any(x["value"]=="Wait for the signed diagnostic scope." for x in context)
            queue=answer(test_ticket,"manager","Why is it waiting for approval?","auto",{"findings":[]})
            assert "no active manager hold" in queue["reply"]

            leak={"status":"paused_for_approval","category":"plumbing",
                  "description":"Restroom leak in Building B, Suite 104","location":"Building B / Suite 104"}
            question="What is your recommendation based on the information you have about this ticket and about coverage?"
            advice=answer(leak,"manager",question,"auto",{"findings":[]},["What does the contract cover?"])
            assert advice["agent"]=="Maintenance Specialist"
            assert "still active" in advice["reply"] and "onsite Facilities" in advice["reply"]
            assert "before authorizing" in advice["reply"]
            assert {"Maintenance Specialist","Contract Specialist"} <= {x["specialist"] for x in advice["evidence"]}
            with patch("gemini_contract._explain",return_value="Ask the contract owner."):
                incomplete=answer(leak,"manager",question,"auto",{"findings":[]},use_gemini=True)
                assert incomplete["model_status"]=="recommendation_missing_next_step"
                assert incomplete["reply"]==advice["reply"]
            lookup=answer(leak,"manager","What does the contract cover?","auto",{"findings":[]})
            assert lookup["agent"]=="Contract Specialist"

            overview="What can you tell me about this ticket?"
            first=answer(leak,"manager",overview,"auto",{"findings":[]})
            follow_up="What do you do to confirm asset or contract coverage and what work scope would be first, you think?"
            after=answer(leak,"manager",follow_up,"auto",{"findings":[]},[overview])
            assert "Restroom leak" in first["reply"] and after["reply"] != first["reply"]
            assert "onsite Facilities" in after["reply"] and after["agent"]=="Maintenance Specialist"
            implicit=answer(leak,"manager","What would you check first?","auto",{"findings":[]},[overview,follow_up])
            assert "onsite Facilities" in implicit["reply"]
            invoice_review={"findings":[{"label":"Work completion","value":"No verified completion report."}],
              "invoice_links":[{"id":"INV-DEMO","status":"hold_mismatch","amount":"750","approved_amount":"600","variance":"150"}]}
            bill=answer(test_ticket,"manager","What should I do about this invoice?","auto",invoice_review)
            assert bill["agent"]=="Invoice & Budget Specialist" and "$150.00" in bill["reply"]
            assert "correction" in bill["reply"] and any(x["label"]=="Completion evidence" for x in bill["evidence"])
            restricted=answer(test_ticket,"employee","What should I do about this invoice?","auto",invoice_review)
            assert restricted["model_status"]=="role_restricted" and "$150.00" not in restricted["reply"]



            assert a.get(p+"contracts").status_code==403 and a.get(p+"metrics").status_code==403
            assert a.get("/portal/contract-source/DEMO-HVAC-2026").status_code==403
            assert len(manager.get(p+"contracts").json()["contracts"])==6
            saved_budget = manager.get(p+"metrics").json()
            classify = "Should this replacement cost be CapEx or OpEx? The invoice doesn't describe the scope."
            for path in ("chat", f"tickets/{work}/chat"):
                uncertain = manager.post(p+path,json={"message":classify,"use_gemini":False}).json()
                assert uncertain["lookup_outcome"]=="clarify" and "Ask Finance" in uncertain["reply"], uncertain
                assert "Hold off on posting" in uncertain["reply"] and "workspace_view" not in uncertain, uncertain
            assert manager.get(p+"metrics").json() == saved_budget
            payment_query = "Provide me the finance status about our contract payment."
            ambiguous = manager.post(p+"chat", json={"message":payment_query}).json()
            assert ambiguous["lookup_outcome"]=="clarify" and "Which contract or vendor" in ambiguous["reply"], ambiguous
            follow_pay = manager.post(p+"chat", json={"message":"Cedar Peak Mechanical","conversation":[
                {"speaker":"user","text":payment_query},{"speaker":"assistant","text":ambiguous["reply"]}]}).json()
            assert follow_pay["workspace_view"]=="contract_payments", follow_pay
            assert follow_pay["payment_contracts"][0]["contract_id"]=="DEMO-HVAC-2026", follow_pay
            assert any("On hold" in item["label"] for item in follow_pay["payment_contracts"][0]["invoices"]), follow_pay
            all_pay = manager.post(p+"chat", json={"message":"Show payment status across all contracts."}).json()
            assert len(all_pay["payment_contracts"])==6 and "breakdown" in all_pay["reply"], all_pay
            no_access = a.post(p+"chat", json={"message":payment_query}).json()
            assert no_access["model_status"]=="role_restricted" and "payment_contracts" not in no_access, no_access
            # A named vendor and period survive service and paid-total follow-ups in this thread.
            vendor_thread = []
            def vendor_turn(message):
                result = manager.post(p+"chat", json={"message":message, "conversation":vendor_thread}).json()
                vendor_thread.extend([{"speaker":"user","text":message},{"speaker":"assistant","text":result["reply"]}])
                return result
            with patch("backend.src.facilities.agents.chat_coordinator.interpret_manager_intent", return_value="contract_inventory"):
                first_vendor = vendor_turn("Provide all history about the HVAC contractor.")
                assert first_vendor["agent"] == "Facilities Analytics" and first_vendor["analytics_context"]["scope"] == "DEMO-MECHANICAL", first_vendor
                assert first_vendor["reply"] == "What time frame should I check?", first_vendor
                visit_vendor = vendor_turn("How many services were provided by this company?")
                assert visit_vendor["lookup_outcome"] == "clarify" and visit_vendor["reply"] == "What time frame should I check?", visit_vendor
                recent_vendor = vendor_turn("The last six months")
                assert recent_vendor["lookup_outcome"] == "match" and "Cedar Peak Mechanical" in recent_vendor["reply"], recent_vendor
                paid_vendor = vendor_turn("How much money did we pay them?")
                assert "Cedar Peak Mechanical" in paid_vendor["reply"] and "simulated payments" in paid_vendor["reply"], paid_vendor
                assert paid_vendor["analytics_context"]["period"] == recent_vendor["analytics_context"]["period"], paid_vendor
            other_vendor = manager.post(p+"chat",json={"message":"How many visits did Harborline Elevator Services provide in 2026?"}).json()
            assert "Harborline Elevator Services" in other_vendor["reply"] and "2026-01-01" in other_vendor["reply"], other_vendor
            category_visits = manager.post(p+"chat",json={"message":"How many HVAC service visits were completed in 2026?"}).json()
            assert "HVAC had" in category_visits["reply"] and "verified service visit" in category_visits["reply"], category_visits
            category_agreements = manager.post(p+"chat",json={"message":"How many elevator agreements do we have?"}).json()
            assert "1 agreement on file for elevator" in category_agreements["reply"], category_agreements
            full_count = manager.post(p+"chat",json={"message":"How many contracts do we have?"}).json()
            assert "6 agreements on file" in full_count["reply"], full_count
            forbidden_vendor = a.post(p+"chat",json={"message":"How much did we pay Cedar Peak Mechanical this year?"}).json()
            assert forbidden_vendor["model_status"] == "role_restricted" and "$" not in forbidden_vendor["reply"], forbidden_vendor
            from backend.src.facilities.reporting.vendor_activity import answer_vendor_query
            import sqlite3
            fixture_dir = Path(temp) / "independent-fixture-databases"
            fixture_dir.mkdir(exist_ok=True)
            vendor_db = fixture_dir / "vendor-fixture.sqlite"
            with closing(sqlite3.connect(vendor_db)) as db, db:
                db.execute("CREATE TABLE portal_service_reports(work_order,report_id,completed_on,verified_at,scope DEFAULT 'demo work')")
                db.executemany("INSERT INTO portal_service_reports (work_order,report_id,completed_on,verified_at) VALUES (?,?,?,?)", [
                    ("hv1","V1","2026-06-01","2026-07-03"), ("hv2","V2","2026-07-02",None),
                    ("el1","V3","2026-07-03","2026-07-04"), ("unknown","V4","2026-07-01","2026-07-04")])
                db.execute("CREATE TABLE invoices(work_order,id,cents,status,paid_at)")
                db.executemany("INSERT INTO invoices VALUES (?,?,?,?,?)",[
                    ("hv1","P1",23456,"simulated_paid","2026-07-02"), ("el1","P2",55555,"simulated_paid","2026-07-03"),
                    ("hv2","P3",90000,"approved","2026-07-03"), ("hv2","P4",80000,"simulated_paid","2025-07-03")])
            directory = manager.get(p+"contracts").json()["contracts"]
            exact = answer_vendor_query(("history","Cedar Peak Mechanical","2026"),directory,
                lambda: {"hv1":"DEMO-HVAC-2026","hv2":"DEMO-HVAC-2026","el1":"DEMO-ELEV-2026"},path=vendor_db)
            assert "1 verified service visit" in exact["reply"] and "$234.56" in exact["reply"] and "may be incomplete" in exact["reply"], exact
            # Explicitly prove the category, date, and payment-status filters.
            import sqlite3
            from backend.src.facilities.reporting.spending import answer_spending
            ledger_file = fixture_dir / "isolated-spend-test.sqlite"
            with closing(sqlite3.connect(ledger_file)) as ledger_db, ledger_db:
                ledger_db.execute("CREATE TABLE invoices(work_order text, cents integer, status text, paid_at text)")
                ledger_db.executemany("INSERT INTO invoices VALUES (?,?,?,?)", [
                    ("hvac-a", 25000, "simulated_paid", "2026-01-01T00:00:00Z"),
                    ("hvac-b", 5750, "simulated_paid", "2026-12-31T23:59:59Z"),
                    ("elev-a", 80000, "simulated_paid", "2026-07-01T00:00:00Z"),
                    ("hvac-a", 60000, "approved", "2026-05-01T00:00:00Z"),
                    ("hvac-a", 90000, "simulated_paid", "2025-12-31T23:59:59Z"),
                ])
            categories = lambda: {"hvac-a":"hvac", "hvac-b":"hvac", "elev-a":"elevator"}
            with patch("invoice_ledger._ledger_path", return_value=ledger_file):
                hvac = answer_spending("How much did we spend on HVAC in 2026?", ticket_categories=categories)
                assert "$307.50" in hvac["reply"], hvac
                elevator = answer_spending("How much did we spend on elevators in 2026?", ticket_categories=categories)
                assert "$800.00" in elevator["reply"], elevator
                portfolio = answer_spending("What was overall Facilities spending in 2026?", ticket_categories=categories)
                assert "$1,107.50" in portfolio["reply"], portfolio
                incomplete = answer_spending("How much did we spend on HVAC in 2026?",
                                             ticket_categories=lambda: {"hvac-a":"hvac", "elev-a":"elevator"})
                assert incomplete["lookup_outcome"]=="missing" and "$" not in incomplete["reply"], incomplete
            spend_question = "How much money did we spend on HVAC?"
            spend = manager.post(p+"chat", json={"message":spend_question}).json()
            assert spend["lookup_outcome"]=="clarify" and "What date range" in spend["reply"], spend
            selected = manager.post(p+"tickets/"+work+"/chat", json={"message":spend_question}).json()
            assert selected["reply"]==spend["reply"], selected
            with patch("backend.src.facilities.agents.gemini_contract._explain",
                       return_value='{"mode":"reply","reply":"Please select a ticket."}') as model:
                live_plan = manager.post(p+"chat", json={"message":spend_question, "use_gemini":True}).json()
                assert model.call_count==1 and live_plan["reply"]==spend["reply"], live_plan
            follow = manager.post(p+"chat", json={"message":"The budget snapshot", "conversation":[
                {"speaker":"user","text":spend_question}, {"speaker":"assistant","text":spend["reply"]}]}).json()
            assert follow["lookup_outcome"]=="match" and "$1,200.00" in follow["reply"], follow
            assert "no recorded date range" in follow["reply"] and "$2,100" not in follow["reply"], follow
            other = manager.post(p+"chat", json={"message":"Show elevator spending in the budget snapshot."}).json()
            assert "$420.00" in other["reply"] and "$1,200.00" not in other["reply"], other
            historical = manager.post(p+"chat", json={"message":"How much did we spend on HVAC in 2022?"}).json()
            assert "2022-01-01" in historical["reply"] and "no simulated payments" in historical["reply"], historical
            building = manager.post(p+"chat", json={"message":"What was HVAC spending for Building A in 2022?"}).json()
            assert building["lookup_outcome"]=="clarify" and "per" not in building.get("workspace_view",""), building
            restricted = a.post(p+"chat", json={"message":"Show HVAC spending in the budget snapshot."}).json()
            assert restricted["model_status"]=="role_restricted" and "$" not in restricted["reply"], restricted
            inventory = manager.post(p+"chat",json={"message":"I want you to provide me all the contracts we have."}).json()
            assert "6 contracts" in inventory["reply"] and inventory.get("lookup_outcome")=="match", inventory
            assert inventory["workspace_view"]=="contract_inventory" and len(inventory["contracts"])==6
            mechanical = next(x for x in inventory["contracts"] if x["document_id"]=="DEMO-HVAC-2026")
            assert mechanical["vendor_name"]=="Cedar Peak Mechanical"
            assert mechanical["vendor_name"] in inventory["reply"]
            with patch("backend.src.facilities.agents.gemini_contract._explain",
                       return_value="contract_inventory") as model:
                contractors = manager.post(p+"chat", json={"message":"Provide contractor information.",
                                                          "use_gemini":True}).json()
                assert model.called and contractors["contracts"] == inventory["contracts"], contractors
            with patch("backend.src.facilities.agents.gemini_contract._explain",
                       return_value=json.dumps({"mode":"ticket_lookup","order":"created_desc","limit":1,
                                                "status":"open"})) as model:
                latest = manager.post(p+"chat", json={
                    "message":"Which ticket came in last that still needs work?", "use_gemini":True}).json()
                assert model.called and len(latest["priorities"]) == 1, latest
                assert latest["priorities"][0]["work_order"] in latest["reply"], latest
                assert latest["source"] == "records", latest
            from backend.src.facilities.agents.worklist import newest_ticket_lookup
            def history(ident):
                return [SimpleNamespace(created_at=stamp, values={"portal_owner":"employee-a"})
                        for stamp in {"older":["2026-12-19T13:40:00+00:00","2026-12-19T11:00:00+00:00"],
                                      "newer":["2026-12-19T12:00:00+00:00"],
                                      "closed":["2026-12-19T13:00:00+00:00"]}[ident]]
            rows = [{"id":ident,"status":status,"description":"Fictional fixture"} for ident,status in
                    (("older","new_request"),("closed","closed"),("newer","new_request"))]
            assert newest_ticket_lookup(rows, history, "open")["priorities"][0]["work_order"] == "newer"
            assert newest_ticket_lookup(rows, history, "any")["priorities"][0]["work_order"] == "closed"
            original = manager.get("/portal/contract-source/"+mechanical["document_id"])
            assert original.status_code==200 and original.content.startswith(b"%PDF")
            assert a.get("/portal/contract-source/"+mechanical["document_id"]).status_code==403

            assert all(row["title"] in inventory["reply"] for row in manager.get(p+"contracts").json()["contracts"])
            no_access = a.post(p+"chat",json={"message":"I want you to provide me all the contracts we have."}).json()
            assert no_access["model_status"]=="role_restricted" and "6 contracts" not in no_access["reply"]

            requested_view = manager.post(p+"chat",json={"message":"Show me the scheduled inspections."}).json()
            assert requested_view["workspace_view"] == "review_inspections"
            assert "Nothing was changed" in requested_view["reply"]
            disallowed_view = a.post(p+"chat",json={"message":"Open the invoice ledger."}).json()
            assert disallowed_view.get("workspace_view") != "review_invoice_ledger"

            assert manager.get("/portal/contract-source/DEMO-GROUNDS-2026").content.startswith(b"%PDF")
            assert manager.get("/portal/contract-source/DEMO-SPRINKLER-2026").content.startswith(b"%PDF")
            assert a.get("/portal/contract-source/DEMO-SPRINKLER-2026").status_code==403
            fire=manager.post(p+"tickets/"+work+"/chat",json={
                "message":"What does the fire sprinkler inspection contract include?"}).json()
            assert fire["agent"]=="Contract Specialist" and "DEMO-SPRINKLER-2026" in fire["reply"]
            assert any("DEMO-SPRINKLER-2026" in x["path"] for x in fire["links"])
            initial="What does the fire sprinkler inspection contract include?"
            question="How much does it cost per year?"
            with patch("gemini_contract._explain",return_value="The annual inspection fee is $4,800 (F-01).") as follow_model:
                follow=manager.post(p+"tickets/"+work+"/chat",json={
                    "message":question,"history":[initial],"use_gemini":True}).json()
                assert follow["agent"]=="Contract Specialist" and follow["source"]=="gemini"
                assert any("DEMO-SPRINKLER-2026" in x["path"] for x in follow["links"])
                assert follow["evidence"][0]["specialist"] == "Contract Specialist"
                assert "F-01" in follow["evidence"][0]["value"]
                payload=json.loads(follow_model.call_args.args[0])
                fixture=payload["current_ticket_facts"]["contract_library_evidence"]
                assert payload["current_question"]==question and payload["earlier_questions"]==[initial]
                assert "DEMO-SPRINKLER-2026" in fixture and "F-01" in fixture and "4800.00" in fixture
                assert "DEMO-HVAC-2026" not in fixture and "S-01" not in fixture
            off=manager.post(p+"tickets/"+work+"/chat",json={"message":question,"history":[initial]}).json()
            assert off["source"]=="records" and "4800.00" in off["reply"] and "PM-01" not in off["reply"]
            with patch("gemini_contract._explain",side_effect=["maintenance", "Decide whether to authorize diagnosis only."]) as practical:
                next_step=manager.post(p+"tickets/"+work+"/chat",json={
                    "message":"What should I do next?","history":[initial],"use_gemini":True}).json()
                assert next_step["agent"]=="Maintenance Specialist" and next_step["source"]=="gemini"
                inputs = json.loads(practical.call_args.args[0])["current_ticket_facts"]["specialist_inputs"]
                assert {"Maintenance Specialist", "Contract Specialist"} <= {row["specialist"] for row in inputs}
                assert next_step["evidence"] == inputs
            with patch("gemini_contract._explain", return_value="Approval is required under clause C-17."):
                mixed=manager.post(p+"tickets/"+work+"/chat",json={
                    "message":"What should I do next?","use_gemini":True}).json()
                assert mixed["source"]=="records" and mixed["model_status"]=="unverified_approval_claim"
                assert "required under clause C-17" not in mixed["reply"]
                assert len(practical.call_args_list)==2 and "current_ticket_facts" not in json.loads(practical.call_args_list[0].args[0])

            # Chain the same draft, confirmation payload and returned ID across both chat roles.
            complaint = "I'm very cold here."
            original_ids = {row["id"] for row in a.get(p+"tickets").json()["tickets"]}
            started = a.post(p+"chat",json={"message":complaint}).json()["draft"]
            assert started["building"] is None and started["description"] == complaint
            full_draft = a.post(p+"ticket-drafts",json={"message":started["description"] + chr(10) + "Building A, Room 204."}).json()
            assert {row["id"] for row in a.get(p+"tickets").json()["tickets"]} == original_ids
            result = a.post(p+"tickets",json={key:full_draft[key] for key in
                                             ("building","category","location_id","description")})
            assert result.status_code==201,result.text
            ident=result.json()["id"]
            path=p+"tickets/"+ident
            assert ident not in original_ids
            assert ident in {row["id"] for row in manager.get(p+"tickets").json()["tickets"]}
            employee_followup = a.post(p+"chat",json={"message":f"What is the status of {ident}?"}).json()
            assert employee_followup["ticket_context"] == ident
            manager_followup = manager.post(p+"chat",json={"message":f"What kind of ticket is {ident}?"}).json()
            assert manager_followup["ticket_context"] == ident
            assert b.get(path).status_code == 404
            before=manager.get(path).json()["review"]
            with patch("gemini_contract._explain",return_value="A fictional HVAC request.") as model:
                reply=manager.post(path+"/chat",json={"message":"What kind of ticket is this?","use_gemini":True})
                assert reply.status_code==200 and reply.json()["source"]=="gemini",reply.text
                assert json.loads(model.call_args.args[0])["current_question"]=="What kind of ticket is this?"
            with patch("gemini_contract._explain",side_effect=["contract","A contract specialist answered this."]) as model:
                routed=manager.post(path+"/chat",json={"message":"Can you explain what is included in that?","use_gemini":True}).json()
                assert routed["agent"]=="Contract Specialist" and routed["source"]=="gemini"
                assert "exactly one word" in model.call_args_list[0].kwargs["system_instruction"]
            # The model can disambiguate a finance word inside a contract question.
            with patch("gemini_contract._explain",side_effect=["contract", "The agreement sets the service terms."]) as model:
                contract_route=manager.post(path+"/chat",json={
                    "message":"Which clause says whether a separate bill is allowed?",
                    "use_gemini":True}).json()
                assert contract_route["agent"]=="Contract Specialist", contract_route
                assert json.loads(model.call_args_list[0].args[0])["message"].startswith("Which clause")
            # The queue is a permission-scoped lookup, not an operation selected by the model.
            with patch("gemini_contract._explain",return_value="worklist") as model:
                queue_route=manager.post(p+"chat",json={
                    "message":"Give me the handful that really cannot wait.",
                    "use_gemini":True}).json()
                assert model.called and queue_route.get("priorities"), queue_route
            library=manager.post(path+"/chat",json={"message":"What is the generator maintenance contract term?"}).json()
            assert library["agent"]=="Contract Specialist" and "DEMO-GEN-2026" in library["reply"]
            assert any("DEMO-GEN-2026" in link["path"] for link in library["links"])
            forbidden=a.post(path+"/chat",json={"message":"What is the generator maintenance contract term?"}).json()
            assert forbidden["model_status"]=="role_restricted" and "DEMO-GEN-2026" not in forbidden["reply"]
            assert manager.get(path).json()["review"]["revision"]==before["revision"]
            action={"action":"flag","reason":"Wait for verification","revision":before["revision"]}
            assert a.post(path+"/decision",json=action).status_code==403
            assert manager.post(path+"/decision",json={**action,"revision":"stale"}).status_code==409
            assert manager.post(path+"/decision",json=action).status_code==200
            assert manager.get(path).json()["review"]["hold"]
            ledger=manager.get(p+"invoice-ledger").json()
            item=ledger["invoices"][0]
            assert item["variance_cents"]==15000 and {x["id"] for x in item["actions"]}=={"request_correction"}
            assert manager.post(p+"invoice-ledger/"+item["id"]+"/decision",json={
                "action":"approve","revision":item["revision"],"work_verified_for_demo":True}).status_code==409
            assert ledger["paid_total_cents"]==0
            assert manager.post(p+"inspections/run",json={"today":"2027-01-08"}).status_code==200
            assert len(manager.get(p+"inspections").json())==1
            counts=manager.get(p+"metrics").json()
            for words in ("Provide me dashboard", "Could you give me the manager dashboard?",
                          "Show me the Facilities dashboard", "Pull up our operations summary please"):
                for enabled in (False, True):
                    with patch("backend.src.facilities.agents.gemini_contract._explain",
                               return_value="contract_payments"):
                        dashboard = manager.post(p+"chat", json={"message":words,"use_gemini":enabled}).json()
                    assert dashboard.get("workspace_view")=="review_dashboard", dashboard
                    assert f"{counts['open_tickets']} open tickets" in dashboard["reply"], dashboard
                    assert not dashboard.get("payment_contracts"), dashboard
            employee_dashboard = a.post(p+"chat", json={"message":"Provide me dashboard"}).json()
            assert employee_dashboard.get("workspace_view") != "review_dashboard", employee_dashboard
            assert counts["invoices_on_hold"]==1 and counts["simulated_paid_cents"]==0
            ns={"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            with ZipFile(Path(__file__).parent/"data/fixtures/budget_expected.xlsx") as workbook:
                sheet=ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
            expected=[int(el.text) for el in sheet.findall(".//s:c/s:v",ns)]
            got=counts["budget"]
            assert [got[k] for k in ("capex_actual_cents","opex_actual_cents","actual_cents","committed_cents","forecast_cents")]==expected
            assert got["basis"]=="seeded_fictional_snapshot"
            # Case 32 development check: simulate a matching vendor document in this isolated test ledger.
            report_ticket=a.post(p+"tickets",json={"building":"a","category":"hvac","location_id":"ahu-204",
                "description":"Fictional Room 204 air handler needs an approved diagnostic visit."})
            assert report_ticket.status_code==201
            wid=report_ticket.json()["id"]
            rp=p+"tickets/"+wid
            scope=manager.get(rp).json()["review"]
            granted=manager.post(rp+"/decision",json={"action":"approve","revision":scope["revision"],"reason":"Fictional diagnostic test."})
            assert granted.status_code==200, granted.text
            from invoice_ledger import _db,_ledger_path
            from decimal import Decimal
            with _db(_ledger_path(),write=True) as db:
                db.execute("UPDATE invoices SET work_order=?,cents=approved_cents,status='pending_review' WHERE id=?",(wid,item["id"]))
                digest=db.execute("SELECT digest FROM invoice_evidence_bindings WHERE invoice=?",(item["id"],)).fetchone()[0]
            src={"invoice_amount":Decimal(item["approved_cents"])/100,
                 "approved_amount":Decimal(item["approved_cents"])/100,
                 "invoice_work_order_ref":wid,"invoice_source":item["source"]}
            review_url=p+"invoice-ledger/"+item["id"]+"/decision"
            approval={"action":"approve","revision":item["revision"],"work_verified_for_demo":True}
            with patch("invoice_ledger._verified_evidence",return_value=(src,digest)):
                missing=manager.post(review_url,json=approval)
                assert missing.status_code==409 and "service report" in missing.json()["detail"],missing.text
                report_body={"completed_on":"2026-12-01","visit_ref":"DEMO-VISIT-204","summary":"Completed the approved diagnostic checks and documented findings."}
                assert b.post(rp+"/service-report",json=report_body).status_code==404
                submitted=a.post(rp+"/service-report",json=report_body)
                assert submitted.status_code==201,submitted.text
                ident=submitted.json()["report_id"]
                verify={"report_id":ident}
                assert a.post(rp+"/service-report/verify",json=verify).status_code==403
                assert manager.post(review_url,json=approval).status_code==409
                assert manager.post(rp+"/service-report/verify",json={"report_id":"SR-0000000000000000"}).status_code==409
                assert manager.post(rp+"/service-report/verify",json=verify).status_code==200
                assert manager.post(rp+"/service-report/verify",json=verify).status_code==409
                saved=manager.get(rp+"/service-report").json()["report"]
                assert saved["report_id"]==ident and saved["verified_by"]=="manager"
                inv=manager.get(p+"invoice-ledger",params={"invoice":item["id"]}).json()
                assert inv["invoices"][0]["service_report_id"]==ident
                succeeded=manager.post(review_url,json=approval)
                assert succeeded.status_code==200 and succeeded.json()["status"]=="approved",succeeded.text
                assert manager.get(p+"invoice-ledger").json()["paid_total_cents"]==0
            from base64 import b64encode
            from io import BytesIO
            from PIL import Image
            photo = BytesIO()
            Image.new("RGB", (24, 12), (30, 120, 180)).save(photo, "PNG")
            payload = dict(building="a", category="hvac", location_id="ahu-204",
                           description="The AC blows warm air in Building A Room 204.")
            count = len(a.get(p+"tickets").json()["tickets"])
            assert a.post(p+"tickets",json={**payload,"photo_base64":b64encode(b"not a photo").decode()}).status_code==422
            assert len(a.get(p+"tickets").json()["tickets"])==count
            saved = a.post(p+"tickets",json={**payload,"photo_base64":b64encode(photo.getvalue()).decode()})
            assert saved.status_code==201,saved.text
            photo_path = p+"tickets/"+saved.json()["id"]+"/photo"
            assert b.get(photo_path).status_code==404
            assert b.get(photo_path,params={"content":True}).status_code==404
            assert "content" not in a.get(photo_path).json()["photo"]
            assert manager.get(photo_path,params={"content":True}).json()["photo"]["content"].startswith("/9j/")
            assert b.post(p+"session/logout",json={}).status_code==200
            assert b.get(p+"session").status_code==401 and a.get(p+"session").status_code==200
        # A new session registry must still see the same SQLite-backed ticket and review.
        with TestClient(create_app(),headers=header) as fresh:
            login(fresh,"manager","manager","FACILITIES_MANAGER_PASSWORD")
            assert fresh.get(path).json()["review"]["hold"]
            assert fresh.get(photo_path,params={"content":True}).json()["photo"]["content"].startswith("/9j/")
        with TestClient(create_app(),headers=header) as resumed:
            login(resumed,"employee-a","employee","FACILITIES_EMPLOYEE_A_PASSWORD")
            saved_context = resumed.get(memory).json()
            assert saved_context["revision"] == 1 and saved_context["draft"] == snapshot["draft"]
            assert saved_context["messages"] == []
            assert resumed.put(memory,json={"revision":1,"messages":[],"draft":None}).status_code == 200
            assert resumed.get(memory).json()["draft"] is None
        verify_classroom_layout(temp)
    print("PASS: private transport, role isolation, specialist chat, stale decisions, held invoice, inspection, PDF library, persistence and budget worksheet.")

if __name__=="__main__":
    main()

