"""Streamlit UI regression tests with a fake API; no network, writes or secrets."""
import sys
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


class FakeAPI:
    def __init__(self, role):
        self.role = role
        self.username = "employee-a" if role == "employee" else role
        self.revision = "revision-1"
        self.decisions = []
        self.posts = []
        self.chats = []
        self.invoice_decisions = []

    def identity(self):
        return {"role": self.role, "username": self.username}

    def tickets(self):
        return [{"id":"WO-DEMO-1", "description":"Synthetic HVAC issue"}]

    def ticket(self, ticket_id):
        data = {**self.tickets()[0], "status":"paused_for_approval"}
        if self.role == "manager":
            data["review"] = {"revision":self.revision,
                              "actions":[{"id":"flag","label":"Flag and hold","reason_required":True}],
                              "findings":[], "invoice_links":[{"id":"INV-DEMO-1"}]}
        return data

    def ticket_photo(self, ticket_id, *, content=False):
        return None

    def metrics(self):
        return {"open_tickets":1, "awaiting_approval":1, "invoices_on_hold":0,
                "simulated_paid_cents":0, "approved_unpaid_cents":60000, "budget":{"actual_cents":None}}

    def catalog(self):
        return {"buildings":{"a":{"label":"A","issues":{"hvac":{"r1":"Room 1"}}}},
                "issue_labels":{"hvac":"HVAC"}}

    def draft_ticket(self, message, use_gemini):
        return {"building":"a","category":"hvac","location_id":"r1","description":message,"source":"catalog"}

    def submit_ticket(self, building, category, location_id, description):
        self.posts.append((building, category, location_id, description))
        return {"id":"WO-DEMO-2"}

    def ask(self, ticket_id, message, specialty, use_gemini, history, conversation_only=False, *, conversation=()):
        self.chats.append((ticket_id, message, specialty, use_gemini, history))
        if self.role == "manager" and message in {"Open dashboard", "Provide me dashboard"}:
            return {"agent":"Facilities Assistant","reply":"I opened the operations summary.",
                    "source":"records","workspace_view":"review_dashboard"}

        if message == "I want to report a facilities issue.":
            return {"agent":"Facilities Request Assistant","source":"records","start_intake":True}
        return {"agent":"Specialist","reply":"Synthetic answer","source":"gemini" if use_gemini else "records"}

    def invoice_ledger(self, invoice=None):
        return {"invoices":[{"id":"INV-DEMO-1", "work_order":"WO-DEMO-1", "revision":3,
                              "cents":13500,"approved_cents":12000,"status":"hold",
                              "actions":[{"id":"request_correction","label":"Request correction","reason_required":True}]}]}

    def invoice_decision(self, invoice, action, revision, reason, verified):
        self.invoice_decisions.append((invoice,action,revision,reason,verified))
        return {"status":"correction_requested"}

    def ticket_decision(self, ticket_id, action, revision, reason):
        self.decisions.append((ticket_id, action, revision, reason))
        return {"message":"Decision recorded by test backend"}


class FrontendTest(unittest.TestCase):
    def app(self, role):
        api = FakeAPI(role)
        at = AppTest.from_file(str(HERE/"streamlit_app.py"), default_timeout=15)
        at.session_state["api"] = api
        at.run()
        self.assertFalse(at.exception)
        return at, api

    def navigate(self, at, page):
        if page == "Dashboard":
            at.chat_input[0].set_value("Open dashboard").run()
        self.assertTrue(at.chat_input)
        self.assertFalse(at.exception)

    def select_chat_ticket(self, at, ticket_id):
        at.session_state["chat_switch_to"] = ticket_id
        at.run()
        self.assertFalse(at.exception)

    def start_request_in_chat(self, at):
        at.chat_input[0].set_value("I want to report a facilities issue.").run()
        self.assertFalse(at.exception)

    def click(self, at, label):
        next(button for button in at.button if button.label == label).click().run()
        self.assertFalse(at.exception)

    def test_employee_workspace_displays_only_authenticated_username(self):
        for username, other in (("employee-a", "employee-b"), ("employee-b", "employee-a")):
            with self.subTest(username=username):
                api = FakeAPI("employee")
                api.username = username
                at = AppTest.from_file(str(HERE/"streamlit_app.py"), default_timeout=15)
                at.session_state["api"] = api
                at.session_state["next_page"] = "Specialist chat"
                at.run()
                self.assertFalse(at.exception)
                brand, = [x.value for x in at.get("html") if '<div class="facilities-brand">' in x.value]
                self.assertIn(f'Employee {username[-1].upper()}</span>', brand)
                self.assertNotIn(f'Employee {other[-1].upper()}</span>', brand)
                self.assertEqual([button.label for button in at.sidebar.button], ["Sign out"])

    def test_manager_header_has_one_title_and_short_identity(self):
        for username, label in (("manager", "Manager"), ("manager-2", "Assistant Manager")):
            with self.subTest(username=username):
                at, api = self.app("manager")
                api.username = username
                at.run()
                self.assertFalse(at.exception)
                brand, = [x.value for x in at.get("html") if '<div class="facilities-brand">' in x.value]
                self.assertIn("<h1>Facilities Assistant</h1>", brand)
                self.assertIn(f'>{label}</span>', brand)
                self.assertFalse(any("Talk to your assistant" in node.value for node in at.header))
                self.assertFalse(any("Signed in as" in node.value for node in at.text))
                self.assertFalse(any(node.value == "**Chat**" for node in at.markdown))
                self.assertTrue(at.chat_input)

    def test_employee_resumes_draft_without_model_or_submission(self):
        api = FakeAPI("employee")
        stored = "The office is too cold in Building A Room 1."
        api.chat_memory = lambda: {"revision":2, "draft":stored, "waiting":False,
                                   "messages":[{"speaker":"user","text":stored}]}
        calls = []
        original = api.draft_ticket
        api.draft_ticket = lambda message, live: (calls.append(live), original(message,live))[1]
        api.save_chat_memory = lambda revision, messages, draft, waiting: {"revision":revision+1}
        at = AppTest.from_file(str(HERE/"streamlit_app.py"), default_timeout=15)
        at.session_state["api"] = api
        at.session_state["next_page"] = "Specialist chat"
        at.run()
        self.assertFalse(at.exception)
        self.assertEqual(calls,[False])
        self.assertEqual(api.chats,[])
        self.assertEqual(api.posts,[])
        self.assertTrue(any("Unsubmitted draft restored" in c.value for c in at.caption))
        at.chat_input(key="chat-intake-message").set_value("Resume my draft").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"],stored)
        self.assertEqual(api.posts,[])

    def test_employee_intake_stays_in_chat_and_only_submits_on_confirmation(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        self.assertFalse(at.sidebar.radio)
        self.assertEqual(api.posts, [])
        at.chat_input(key="chat-intake-message").set_value("Discard this draft").run()
        self.assertTrue(any("I discarded the draft" in x.value for x in at.text))
        self.assertEqual(api.posts, [])
        self.start_request_in_chat(at)
        self.assertFalse(at.text_area)
        at.chat_input(key="chat-intake-message").set_value("Fictional HVAC problem").run()
        self.assertFalse(at.exception)
        self.assertEqual(api.posts, [])
        self.assertTrue(any(x.value == "Fictional HVAC problem" for x in at.text))
        self.assertFalse(any(x.label == "Building" for x in at.selectbox))
        self.click(at, "Confirm and submit")
        self.assertEqual(api.posts, [("a", "hvac", "r1", "Fictional HVAC problem")])
        self.assertEqual([row[1] for row in api.chats], ["I want to report a facilities issue."] * 2)
        self.assertFalse(at.sidebar.radio)
        self.assertTrue(any(x.value == "Request saved: WO-DEMO-2" for x in at.text))
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        at.run()
        self.assertEqual(len(api.posts), 1)

    def test_manager_dashboard_separates_operations_payments_and_budget(self):
        at, _ = self.app("manager")
        at.chat_input[0].set_value("Provide me dashboard").run()
        rendered = "\n".join(x.value for x in at.get("html"))
        self.assertIn("1 open", rendered)
        self.assertIn("Awaiting approval</span><strong>1 <small>(100%)", rendered)
        self.assertIn("Paid this month (simulated)</span><strong>$0.00", rendered)
        self.assertIn("Approved, not yet paid</span><strong>$600.00", rendered)
        self.assertTrue(any(c.value == "No budget snapshot is available." for c in at.caption))
        self.assertFalse(at.metric)
        self.assertTrue(at.chat_input)
        self.assertFalse(at.exception)

    def test_dashboard_replaces_previous_results_and_replays_shared_landing(self):
        at, api = self.app("manager")
        original = api.ask
        def ask(ticket_id, message, *args, **kwargs):
            if message == "Show me all ticket statuses.":
                return {"agent":"Facilities Coordinator", "source":"records", "reply":"Here are the ticket statuses.",
                        "workspace_view":"ticket_status_board", "priorities":[
                            {"work_order":"WO-DEMO-1", "priority":"Safety risk", "location":"Building A",
                             "title":"Electrical issue", "status":"new_request", "urgency":"urgent",
                             "next_action":"Verify safely.", "evidence":[]}]}
            if message == "provide me the dashboard about about over all aspect of facility activities":
                message = "Open dashboard"
            return original(ticket_id, message, *args, **kwargs)
        api.ask = ask
        api.metrics = lambda: {"open_tickets":13, "awaiting_approval":9, "invoices_on_hold":1,
                                "simulated_paid_cents":0, "budget":{"actual_cents":262000,
                                "committed_cents":280000,"forecast_cents":700000}}
        at.chat_input[0].set_value("Show me all ticket statuses.").run()
        first = at.session_state["desk_panel_serial"]
        self.assertTrue(any("1 tickets by status" in x.value for x in at.get("html")))
        at.chat_input[0].set_value("provide me the dashboard about about over all aspect of facility activities").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["desk_panel_serial"], first + 1)
        rendered = "\n".join(x.value for x in at.get("html"))
        self.assertIn("Open work queue", rendered)
        self.assertIn("all open tickets, not percent complete", rendered)
        self.assertIn("Awaiting approval</span><strong>9 <small>(69%)", rendered)
        self.assertIn("Other open tickets</span><strong>4 <small>(31%)", rendered)
        self.assertIn("Budget snapshot", rendered)
        self.assertIn("<span>$0</span><span>$4,000</span><span>$8,000</span>", rendered)
        self.assertEqual(rendered.count("$2,620.00"), 1)
        self.assertEqual(rendered.count("$2,800.00"), 1)
        self.assertFalse(at.metric)
        self.assertNotIn("1 tickets by status", rendered)
        at.run()
        self.assertEqual(at.session_state["desk_panel_serial"], first + 1)
        self.assertEqual(api.decisions, [])

    def test_analytics_date_keeps_scope_and_opens_supporting_report(self):
        at, api = self.app("manager")
        scope = {"metric":"visits","scope":"DEMO-MECHANICAL","period":None}
        def ask(*args, **kwargs):
            if args[1] == "year 2026":
                self.assertEqual(kwargs["analytics_context"], scope)
                return {"agent":"Facilities Analytics","source":"records","reply":"Three verified visits.",
                        "workspace_view":"analytics_evidence","analytics_context":scope,
                        "analytics_evidence":{"subject":"Cedar Peak Mechanical","metric":"visits",
                                              "start":"2026-01-01","end":"2026-12-31","visit_count":3,
                                              "visits":[{"id":"REPORT-ONE","date":"2026-07-16","work_order":"WO-DEMO-1",
                                                         "scope":"Fictional service"}]}}
            return {"agent":"Facilities Analytics","source":"records","reply":"What period?",
                    "analytics_context":scope}
        api.ask = ask
        at.chat_input[0].set_value("How many services did this vendor provide?").run()
        self.assertFalse(at.subheader)
        at.chat_input[0].set_value("year 2026").run()
        self.assertTrue(any(h.value=="Cedar Peak Mechanical" for h in at.subheader))
        self.assertTrue(any("2026-07-16 | REPORT-ONE" in e.label for e in at.expander))
        self.click(at, "Open linked work order")
        self.assertEqual(at.session_state["chat-ticket"],"WO-DEMO-1")
        self.assertEqual(api.decisions,[])

    def test_manager_chat_command_prepares_inline_until_human_confirmation(self):
        at, api = self.app("manager")
        self.navigate(at, "Dashboard")
        self.assertTrue(any("1 open" in x.value for x in at.get("html")))
        self.navigate(at, "Specialist chat")
        self.select_chat_ticket(at, "WO-DEMO-1")
        at.chat_input[0].set_value("Please hold this ticket").run()
        self.assertFalse(at.exception)
        self.assertFalse(at.sidebar.radio)
        self.assertEqual(api.decisions, [])
        self.assertEqual([r[1] for r in api.chats], ["Open dashboard"])  # Approval preparation did not call Gemini.
        api.revision = "revision-2"  # UI must not silently adopt a revision it never displayed.
        at.text_area[0].set_value("Needs inspection evidence")
        self.click(at, "Confirm this exact action")
        self.assertEqual(api.decisions, [("WO-DEMO-1", "flag", "revision-1", "Needs inspection evidence")])

    def test_employee_can_ask_for_help_before_describing_the_issue(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        api.ask = lambda *args, **kwargs: {"agent":"Facilities Request Assistant","source":"records","start_intake":True}
        at.chat_input[0].set_value("Can you help me with how I can report an issue?").run()
        self.assertFalse(at.exception)
        self.assertTrue(any("What's going on?" in x.value for x in at.markdown))
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])
        at.chat_input(key="chat-intake-message").set_value("The Room 1 air handler in Building A is blowing warm air.").run()
        self.assertFalse(at.exception)
        review = at.get("flex_container")
        self.assertTrue(any(h.value == "Review your request" for h in at.subheader))
        self.assertFalse(any(getattr(item, "key", None) == "desk_panel" for item in review))
        self.assertEqual(api.posts, [])
        self.click(at, "Confirm and submit")
        self.assertEqual(api.posts, [("a","hvac","r1","The Room 1 air handler in Building A is blowing warm air.")])

    def test_employee_lockout_gives_immediate_help_before_location_confirmation(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        api.ask = lambda *args, **kwargs: {"draft": {"description": "I lost my office key and am locked out.",
                                          "access_issue": True, "source": "catalog",
                                          "immediate_guidance": "Contact onsite Security or the front desk."}}
        at.chat_input[0].set_value("I lost my office key and am locked out.").run()
        self.assertFalse(at.exception)
        self.assertTrue(any("onsite Security" in x.value for x in at.markdown))
        self.assertTrue(any("Which building and office" in x.value for x in at.markdown))
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])

    def test_employee_compact_room_answers_active_draft(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        api.catalog = lambda: {"buildings":{"a":{"label":"A","issues":{"plumbing":{"r204":"Room 204"}}}},
                               "issue_labels":{"plumbing":"Plumbing"}}
        def draft(message, use_gemini):
            return {"building":"a","category":"plumbing",
                    "location_id":"r204" if "room 204" in message.lower() else None,
                    "description":message,"source":"catalog"}
        api.draft_ticket = draft
        for turn in ("there is water leak on building a", "room204"):
            at.chat_input(key="chat-intake-message").set_value(turn).run()
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"],
                         "there is water leak on building a\nroom 204")
        self.assertTrue(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])

    def test_employee_does_not_merge_leak_and_ac(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        calls = []
        def draft(message, use_gemini):
            calls.append(message)
            return {"building":"a", "category":None, "location_id":None,
                    "description":message, "source":"catalog"}
        api.draft_ticket = draft
        leak = "there is water leak on building a"
        ac = "The AC in Room 204 in Building A isn't cooling"
        at.chat_input(key="chat-intake-message").set_value(leak).run()
        at.chat_input(key="chat-intake-message").set_value(ac).run()
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], leak)
        self.assertEqual(calls, [leak, ac])
        self.assertTrue(any("separate Facilities issue" in x.value for x in at.text))
        self.assertEqual(api.posts, [])

    def test_employee_mixed_draft_stops_merging_and_can_start_fresh(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        mixed = "Water leak and no heat in Building A"
        at.session_state["chat_ticket_draft"] = {
            "building":"a", "category":None, "location_id":None, "description":mixed,
            "resolution":{"kind":"multiple_issue_types","blocks":True,
                          "summary":"This draft mentions more than one issue type."}}
        at.chat_input(key="chat-intake-message").set_value("401").run()
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], mixed)
        self.assertTrue(any("haven't added" in t.value for t in at.text))
        self.click(at, "Discard draft and start fresh")
        self.assertNotIn("chat_ticket_draft", at.session_state)
        self.assertEqual(api.posts, [])
        self.assertTrue(at.chat_input)

    def test_employee_contextual_room_handoff(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        api.catalog = lambda: {"buildings":{"a":{"label":"A","issues":{"plumbing":{"r204":"Room 204"}}}},
                               "issue_labels":{"plumbing":"Plumbing"}}
        api.draft_ticket = lambda message, use_gemini: {
            "building":"a", "category":"plumbing", "location_id":None, "description":message, "source":"catalog"}
        calls = []
        def continue_draft(prior, newest):
            calls.append((prior, newest))
            if newest == "also the ac isnt workin":
                return {"intent":"new_report","draft":None}
            return {"intent":"same_report","draft":{"building":"a","category":"plumbing","location_id":"r204",
                    "description":prior+"\nRoom 204","source":"catalog"}}
        api.interpret_draft_turn = continue_draft
        at.chat_input(key="chat-intake-message").set_value("There is a water leak in Building A").run()
        at.chat_input(key="chat-intake-message").set_value("two oh four").run()
        self.assertEqual(calls, [("There is a water leak in Building A", "two oh four")])
        self.assertEqual(at.session_state["chat_ticket_draft"]["location_id"], "r204")
        self.assertTrue(any(b.label == "Confirm and submit" for b in at.button))
        prior = at.session_state["chat_ticket_draft"]["description"]
        at.chat_input(key="chat-intake-message").set_value("also the ac isnt workin").run()
        self.assertEqual(calls[-1], (prior, "also the ac isnt workin"))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], prior)
        self.assertTrue(any("separate issue" in x.value for x in at.text))
        self.assertEqual(api.posts, [])

    def test_employee_equipment_followup_keeps_active_draft(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        def draft(message, use_gemini):
            has_category = "a/c" in message.lower()
            return {"building":"a", "category":"hvac" if has_category else None,
                    "location_id":"r1" if has_category else None,
                    "description":message,"source":"catalog"}
        api.draft_ticket = draft
        for turn in ("Room 1 is uncomfortable", "Building A", "a/c unit"):
            at.chat_input(key="chat-intake-message").set_value(turn).run()
        full = at.session_state["chat_ticket_draft"]["description"]
        self.assertEqual(full, "Room 1 is uncomfortable\nBuilding A\na/c unit")
        self.assertTrue(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])

    def test_employee_followup_keeps_report_and_manual_edits(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        reports = []
        def draft(message, use_gemini):
            reports.append(message)
            return {"building":"a","category":"hvac",
                    "location_id":"r1" if "Room 1" in message else None,
                    "description":message,"source":"catalog"}
        api.draft_ticket = draft
        at.chat_input(key="chat-intake-message").set_value("The Building A air handler is too warm.").run()
        self.assertTrue(any("Which room" in x.value for x in at.markdown))
        self.assertTrue(any(x.value == "The Building A air handler is too warm." for x in at.text))
        self.assertFalse(any("not confirmed" in x.value.lower() for x in at.text))
        self.assertFalse(any(h.value == "Review your request" for h in at.subheader))
        self.assertFalse(any(x.value == "A · HVAC" for x in at.caption))
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        original = at.session_state["chat_ticket_draft"]["description"]
        at.chat_input(key="chat-intake-message").set_value("I'm trying to submit an issue.").run()
        self.assertTrue(any("What's going on?" in x.value for x in at.text))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original)
        original_ask = api.ask
        for help_request in ["Can you help me with how I can report an issue?",
                             "Help me with how I can file a maintenance request"]:
            api.ask = lambda *args, **kwargs: {"start_intake":True}
            at.chat_input(key="chat-intake-message").set_value(help_request).run()
            self.assertIn("What's going on?", at.text[-1].value)
            self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original)
            self.assertEqual(api.posts, [])
        received = []
        def conversation_only(ticket_id, text, specialty, live, history, read_only):
            received.append((text, live, read_only, history))
            return {"reply":"Of course. What do you need help with?", "source":"gemini"}
        api.ask = conversation_only
        for request in ("can help me with something I want my issue", "help me with my issue",
                        "could use some help", "need a hand when you have a minute"):
            at.chat_input(key="chat-intake-message").set_value(request).run()
            self.assertIn("What do you need help with?", at.text[-1].value)
            self.assertEqual(received[-1][:3], (request, True, True))
            if len(received) > 1:
                self.assertIn(received[-2][0], received[-1][3])
            self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original)
            self.assertEqual(api.posts, [])
        api.ask = original_ask
        at.chat_input(key="chat-intake-message").set_value("I want to know if I am asking the right person about my work computer").run()
        self.assertTrue(any("IT support" in x.value for x in at.text))
        self.assertFalse(any("Which building and room" in x.value for x in at.markdown))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original)
        at.chat_input(key="chat-intake-message").set_value("What happens after a report is filed?").run()
        self.assertTrue(any("Synthetic answer" in x.value for x in at.text))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original)
        at.chat_input(key="chat-intake-message").set_value("It started this morning.").run()
        at.chat_input(key="chat-intake-message").set_value("It's in Room 1.").run()
        self.assertFalse(at.exception)
        self.assertEqual(reports[-1], "The Building A air handler is too warm.\nIt started this morning.\nIt's in Room 1.")
        self.assertTrue(any(x.value == reports[-1] for x in at.text))
        self.assertTrue(any(x.value == "A · Room 1 · HVAC" for x in at.caption))
        at.chat_input(key="chat-intake-message").set_value("help me submit a ticket").run()
        self.assertTrue(any(x.value == reports[-1] for x in at.text))
        self.assertFalse(any("help me submit" in x.value and "\n" in x.value for x in at.text))
        self.assertTrue(any(b.label == "Confirm and submit" and not b.disabled for b in at.button))
        self.assertEqual(api.posts, [])

    def test_employee_keeps_new_facilities_issue_separate_and_accepts_short_room(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        calls = []

        def draft(message, use_gemini):
            calls.append((message, use_gemini))
            if message == "The outlet is sparking.":
                return {"immediate_guidance": "Stay clear and contact onsite Facilities now."}
            if message == "The sink is leaking.":
                return {"category": None}
            return {"building": "a", "category": "hvac",
                    "location_id": "r1" if "Room 1" in message else None,
                    "description": message, "source": "catalog"}

        api.draft_ticket = draft
        original = "The air handler at Building A is blowing warm air."
        at.chat_input(key="chat-intake-message").set_value(original).run()
        self.assertFalse(at.exception)

        at.chat_input(key="chat-intake-message").set_value("Start a new ticket.").run()
        self.assertTrue(any("already have an unsent draft" in x.value for x in at.text))
        self.assertEqual(calls, [(original, True)])

        at.chat_input(key="chat-intake-message").set_value("The sink is leaking.").run()
        self.assertTrue(any("separate Facilities issue" in x.value for x in at.text))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original)
        self.assertEqual(calls[-1], ("The sink is leaking.", False))

        at.chat_input(key="chat-intake-message").set_value("The outlet is sparking.").run()
        self.assertTrue(any("Stay clear" in x.value for x in at.text))
        self.assertEqual(calls[-1], ("The outlet is sparking.", False))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original)
        self.assertEqual(api.posts, [])

        at.chat_input(key="chat-intake-message").set_value("1").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], original + "\nRoom 1")
        self.assertTrue(any(h.value == "Review your request" for h in at.subheader))
        self.assertEqual(api.posts, [])
        self.click(at, "Confirm and submit")
        self.assertEqual(api.posts, [("a", "hvac", "r1", original + "\nRoom 1")])

    def test_employee_location_mismatch_keeps_chat_turns_and_waits_for_correction(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        def draft(message, use_gemini):
            building = "a" if "Building A" in message else None
            return {"building":building, "category":"hvac" if building else None,
                    "location_id":"r1" if building and "Room 1 " in message else None,
                    "room_already_reported":bool(not building and "Room 206" in message),
                    "description":message}
        api.draft_ticket = draft
        for msg in ("My AC is not cooling.", "Room 206 next to the conference room.", "Building A"):
            at.chat_input(key="chat-intake-message").set_value(msg).run()
        thread = at.session_state["threads"][None]
        texts = [row[2] for row in thread]
        i = texts.index("Room 206 next to the conference room.")
        self.assertEqual(texts[i+1], "Which building is that in?")
        self.assertEqual(texts[i+2], "Building A")
        self.assertIn("couldn't match Room 206", texts[i+3])
        self.assertIn("directory lists Room 1", texts[i+3])
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])
        at.chat_input(key="chat-intake-message").set_value("Room 1.").run()
        self.assertTrue(any(b.label == "Confirm and submit" for b in at.button))
        self.assertNotIn("Room 206", at.session_state["chat_ticket_draft"]["description"])
        self.assertEqual(api.posts, [])

    def test_employee_resolves_location_and_possible_duplicate_before_confirmation(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.start_request_in_chat(at)
        exact_id = "WO-PORTAL-DEMO-1"
        wrong = "The air handler in Building A, Room 99 is too warm."
        corrected = "The air handler in Building A, Room 1 is too warm."
        draft_calls = []
        status_calls = []

        def draft(description, use_gemini):
            draft_calls.append(description)
            result = {"building":"a", "category":"hvac", "description":description, "source":"catalog"}
            if description == wrong:
                return {**result, "location_id":None, "resolution":{
                    "kind":"location_mismatch", "summary":"Room 99 does not match the directory.",
                    "next_question":"Which room is right?", "blocks":True,
                    "evidence":[{"source":"Facilities directory", "label":"Catalog option", "value":"Room 1"}],
                    "choices":[{"id":"r1", "label":"Room 1"}],
                }}
            return {**result, "location_id":"r1", "resolution":{
                "kind":"possible_duplicate", "summary":"An open request may describe the same issue.",
                "next_question":"Check the match or continue with a new one?", "blocks":True,
                "evidence":[{"source":"Your saved work orders", "label":exact_id, "value":"Waiting for manager review."}],
                "choices":[{"id":exact_id, "label":exact_id}],
            }}

        def read(ident):
            status_calls.append(ident)
            return {"id":ident, "status":"paused_for_approval", "location":"Building A / Room 1"}

        def visible_text():
            return [x.value for x in at.markdown] + [x.value for x in at.text]

        api.draft_ticket = draft
        api.ticket = read
        at.chat_input(key="chat-intake-message").set_value(wrong).run()
        self.assertTrue(any("Room 99 does not match" in text for text in visible_text()))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], wrong)
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])

        self.click(at, "Use Room 1")
        self.assertEqual(draft_calls[-1], corrected)
        self.assertTrue(any("An open request may describe" in text for text in visible_text()))
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])

        at.chat_input(key="chat-intake-message").set_value("Check " + exact_id).run()
        self.assertFalse(at.exception)
        self.assertEqual(status_calls, [exact_id])
        self.assertTrue(any(exact_id + ": Open - waiting for manager review." in text for text in visible_text()))
        self.assertEqual(at.session_state["chat_ticket_draft"]["description"], corrected)
        self.assertFalse(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])

        at.chat_input(key="chat-intake-message").set_value("Continue as a new request.").run()
        self.assertFalse(at.exception)
        self.assertTrue(any(b.label == "Confirm and submit" for b in at.button))
        self.assertEqual(api.posts, [])
        self.click(at, "Confirm and submit")
        self.assertEqual(api.posts, [("a", "hvac", "r1", corrected)])

    def test_manager_chat_button_options_use_backend_snapshot(self):
        at, api = self.app("manager")
        self.navigate(at, "Specialist chat")
        self.select_chat_ticket(at, "WO-DEMO-1")
        at.chat_input[0].set_value("What decisions are available?").run()
        self.assertFalse(at.exception)
        self.assertEqual(api.chats, [])
        self.assertEqual(api.decisions, [])
        api.revision = "revision-2"
        self.click(at, "Flag and hold")
        self.assertEqual(api.decisions, [])
        self.assertEqual(at.session_state["approval_review"]["revision"], "revision-1")
        self.assertFalse(any(b.label == "Prepare a hold for this work order" for b in at.button))
        self.click(at, "Cancel review")
        self.assertEqual(api.decisions, [])

    def test_no_invoice_shortcuts_when_the_work_order_has_no_link(self):
        at, api = self.app("manager")
        original = api.ticket
        def urgent(ticket_id):
            item = original(ticket_id)
            item["review"]["invoice_links"] = []
            item.update(urgency="urgent", safety_action="Verify the reported hazard.")
            return item
        api.ticket = urgent
        self.navigate(at, "Specialist chat")
        self.select_chat_ticket(at, "WO-DEMO-1")
        self.assertFalse(at.exception)
        self.assertFalse(any(b.label in {"Prepare a linked invoice decision", "Check the invoice"} for b in at.button))
        self.assertTrue(any("Verify the reported hazard." in x.value for x in at.warning))
        self.assertTrue(any(b.label == "Flag and hold" for b in at.button))

    def test_manager_chat_can_confirm_uniquely_linked_invoice(self):
        at, api = self.app("manager")
        self.navigate(at, "Specialist chat")
        self.select_chat_ticket(at, "WO-DEMO-1")
        self.click(at, "Prepare a linked invoice decision")
        self.assertFalse(at.sidebar.radio)
        self.assertEqual(api.invoice_decisions, [])
        at.text_area[0].set_value("Variance needs a corrected invoice")
        self.click(at, "Confirm this exact action")
        self.assertEqual(api.invoice_decisions,
                         [("INV-DEMO-1","request_correction",3,"Variance needs a corrected invoice",False)])

    def test_employee_opens_chat_with_signout_only_and_no_manual_pages(self):
        at, api = self.app("employee")
        self.assertEqual([button.label for button in at.sidebar.button], ["Sign out"])
        self.assertFalse(at.sidebar.radio)
        self.assertFalse(at.sidebar.expander)
        self.assertFalse(at.sidebar.selectbox)
        self.assertFalse(at.text_area)
        self.assertTrue(at.chat_input)
        self.assertEqual(api.posts, [])

    def test_natural_next_step_followup_reaches_specialist(self):
        at, api = self.app("manager")
        self.navigate(at, "Specialist chat")
        self.select_chat_ticket(at, "WO-DEMO-1")
        at.chat_input[0].set_value("What is this work order about?").run()
        at.chat_input[0].set_value("What should I do next?").run()
        self.assertFalse(at.exception)
        self.assertEqual(api.chats[-1], ("WO-DEMO-1", "What should I do next?", "auto", True,
                                         ["What is this work order about?"]))
        self.assertEqual(api.decisions, [])

    def test_manager_chat_default_and_typed_review_options(self):
        at, api = self.app("manager")
        self.assertFalse(at.sidebar.radio)
        self.assertEqual([x.label for x in at.sidebar.button], ["Sign out", "Offline vendor review and outbox"])
        self.assertFalse(at.sidebar.radio)
        self.assertFalse(at.sidebar.expander)
        at.chat_input[0].set_value("Can you help me find something?").run()
        self.assertFalse(at.exception)
        self.assertFalse(any(b.label in {"How does review work?", "What can you help with?"} for b in at.button))
        self.navigate(at, "Dashboard")
        self.assertTrue(at.chat_input)
        self.assertFalse(at.sidebar.radio)
        self.select_chat_ticket(at, "WO-DEMO-1")
        at.chat_input[0].set_value("What decisions are available?").run()
        self.assertFalse(at.exception)
        self.assertTrue(any(b.label == "Flag and hold" for b in at.button))
        self.assertEqual(api.decisions, [])

    def test_general_chat_works_without_any_tickets(self):
        for role in ("employee", "manager"):
            with self.subTest(role=role):
                at, api = self.app(role)
                api.tickets = lambda: []
                self.navigate(at, "Specialist chat")
                self.assertFalse(any(b.label.startswith("Prepare a") for b in at.button))
                self.assertFalse(at.selectbox)
                at.chat_input[0].set_value("How do requests work?").run()
                self.assertFalse(at.exception)
                self.assertEqual(api.chats, [(None, "How do requests work?", "auto", True, [])])
                self.assertEqual(api.decisions, [])
                if role == "employee":
                    self.start_request_in_chat(at)
                    self.assertFalse(at.sidebar.radio)
                    self.assertFalse(any(button.label == "Confirm and submit" for button in at.button))
                    self.assertEqual(api.posts, [])

    def test_simulated_alert_can_be_acknowledged_from_the_sidebar(self):
        at, api = self.app("manager")
        api.identity = lambda: {"role": "manager", "username": "manager", "simulated_ticket_notices": True}
        acknowledgments = []
        api.ticket_notices = lambda: [{"event": "urgent", "ticket": "WO-DEMO-1",
                                      "status": "open", "state": "simulated",
                                      "acknowledged_by": "manager" if acknowledgments else None,
                                      "can_acknowledge": not acknowledgments}]
        api.acknowledge_ticket_alert = acknowledgments.append
        at.run()
        self.assertFalse(at.exception)
        at.sidebar.button(key="sim-ack-WO-DEMO-1-urgent").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(acknowledgments, ["WO-DEMO-1"])
        self.assertTrue(any(x.value == "Acknowledged" for x in at.sidebar.caption))

    def test_chat_starts_general_even_with_existing_work_orders(self):
        for role in ("employee", "manager"):
            with self.subTest(role=role):
                at, api = self.app(role)
                self.navigate(at, "Specialist chat")
                if role == "employee":
                    self.assertFalse(at.sidebar.selectbox)
                else:
                    self.assertFalse(at.sidebar.selectbox)
                at.chat_input[0].set_value("What can you help me with?").run()
                self.assertFalse(at.exception)
                self.assertEqual(api.chats, [(None, "What can you help me with?", "auto", True, [])])
                self.assertEqual(api.posts, [])

    def test_worklist_opens_side_panel_only_after_agent_reply(self):
        at, api = self.app("manager")
        self.navigate(at, "Specialist chat")
        self.assertFalse(any("priorities" in h.value for h in at.subheader))
        def brief(*args, **kwargs):
            return {"agent": "Facilities Coordinator", "reply": "Check the reported hazard first.",
                    "source": "records", "workspace_view": "worklist",
                    "evidence": [{"specialist": "Maintenance", "label": "WO-DEMO-1",
                                  "value": "Safety concern reported"}],
                    "priorities": [{"work_order": "WO-DEMO-1", "priority": "Reported safety risk",
                                    "location": "Room 1", "title": "Synthetic HVAC issue",
                                    "next_action": "Have onsite Facilities confirm the hazard.",
                                    "evidence": [{"specialist": "Maintenance", "value": "Safety concern reported"}]}]}
        api.ask = brief
        at.chat_input[0].set_value("What should I handle today?").run()
        self.assertFalse(at.exception)
        self.assertTrue(any("priorities" in h.value for h in at.subheader))
        self.assertFalse(at.sidebar.selectbox)
        self.assertTrue(any("Supporting records" in e.label for e in at.expander))
        self.assertTrue(any("Have onsite Facilities" in t.value for t in at.text))
        at.button(key="priority-open-1-WO-DEMO-1").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["chat-ticket"], "WO-DEMO-1")
        self.assertEqual(api.posts, [])
        self.assertEqual(api.decisions, [])

    def test_all_ticket_statuses_keeps_details_only_in_the_side_panel(self):
        at, api = self.app("manager")
        def status(order, title, state, level):
            return {"work_order":order,"priority":"Reported safety risk" if level=="urgent" else "Closed or completed",
                    "location":"Building A","title":title,"status":state,"urgency":level,
                    "next_action":"Verify safely." if level=="urgent" else "","evidence":[]}
        api.ask = lambda *args, **kwargs: {
            "agent":"Facilities Coordinator","source":"records","workspace_view":"ticket_status_board",
            "reply":"I found 2 tickets and put the statuses beside our chat, ranked by urgency.",
            "priorities":[status("WO-DEMO-1","Electrical hazard example","new_request","urgent"),
                          status("WO-DEMO-2","Replaced valve example","closed","none")]}
        at.chat_input[0].set_value("Show all ticket statuses").run()
        self.assertFalse(at.exception)
        self.assertTrue(any(h.value=="All ticket statuses" for h in at.subheader))
        self.assertEqual(sum(t.value=="Electrical hazard example" for t in at.text),1)
        self.assertEqual(sum(t.value=="Replaced valve example" for t in at.text),1)
        self.assertTrue(any(t.value=="Status: Closed" for t in at.text))
        summaries = [node.value for node in at.get("html") if "tickets by status" in node.value]
        self.assertEqual(len(summaries), 1)
        self.assertIn("2 tickets by status", summaries[0])
        self.assertIn("Urgent open", summaries[0])
        self.assertIn("Closed / rejected", summaries[0])
        next(button for button in at.button if button.key == "desk_close_results").click().run()
        self.assertFalse(any(h.value == "All ticket statuses" for h in at.subheader))
        self.assertTrue(at.chat_input)
        at.chat_input[0].set_value("Show all ticket statuses").run()
        self.assertTrue(any(h.value == "All ticket statuses" for h in at.subheader))
        self.assertEqual(api.decisions, [])

    def test_contract_payment_status_keeps_invoice_details_in_panel(self):
        at, api = self.app("manager")
        api.ask = lambda *args, **kwargs: {
            "agent":"Invoice & Budget","source":"records","workspace_view":"contract_payments",
            "reply":"The invoice is on hold. I put the details beside our chat.",
            "payment_contracts":[{"title":"HVAC agreement","vendor":"Cedar Peak Mechanical","contract_id":"DEMO-HVAC-2026",
                                  "invoices":[{"id":"SYN-INV-1","work_order":"WO-DEMO-1",
                                               "label":"On hold: invoice and approved amount differ","amount":"$750.00"}]}]}
        at.chat_input[0].set_value("Show payment status for the HVAC contract.").run()
        self.assertFalse(at.exception)
        self.assertTrue(any(h.value=="Contract payment status" for h in at.subheader))
        self.assertEqual(sum("$750.00" in value.value for value in at.text),1)
        self.assertTrue(at.chat_input)
        self.assertEqual(api.decisions, [])

    def test_manager_vendor_proposals_separate_held_mail_and_open_pdf(self):
        at, api = self.app("manager")
        api.ask = lambda *a, **kw: {"agent":"Facilities Assistant", "reply":"Pending review.",
                                    "source":"records", "workspace_view":"review_vendor_proposals"}
        api.vendor_proposals = lambda: [
            {"id":"DEMO-QUOTE", "title":"Fictional quote", "vendor_name":"Cedar Peak",
             "work_order":"WO-DEMO-1", "status":"pending_review", "has_pdf":True},
            {"id":"DEMO-HOLD", "title":"Sender needs verification", "status":"hold_sender", "has_pdf":False},
        ]
        fetched = []
        api.vendor_proposal_reply_preview = lambda ident: {
            "to":"quotes@example.invalid", "subject":"Fictional receipt", "body":"Thanks for the quote.",
            "fictional":True, "send_enabled":False,
        }
        api.vendor_proposal_pdf = lambda ident: fetched.append(ident) or b"%PDF-1.4\\n"
        at.chat_input[0].set_value("Show me pending vendor quotes").run()
        self.assertFalse(at.exception)
        self.assertTrue(any(x.value == "Proposals pending review" for x in at.subheader))
        self.assertTrue(any(x.value == "Sender needs verification" for x in at.text))
        self.assertFalse(fetched)
        at.button(key="proposal-DEMO-QUOTE").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(fetched, ["DEMO-QUOTE"])
        api.analyze_vendor_proposal = lambda ident, use_gemini=False: {
            "source":"records", "evidence":[{"page":1,"text":"Proposed price: USD 600.00."}],
            "checks":["Verify the approved budget."],
        }
        at.button(key="proposal-evidence-DEMO-QUOTE").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(any(x.value == "Page 1: Proposed price: USD 600.00." for x in at.text))
        self.assertTrue(any(x.value == "Verify the approved budget." for x in at.text))
        at.button(key="proposal-reply-DEMO-QUOTE").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(any(x.value == "Fictional reply preview. Sending is disabled." for x in at.caption))
        self.assertTrue(any(x.value == "To: quotes@example.invalid" for x in at.text))
        self.assertFalse(api.decisions or api.posts or api.invoice_decisions)

    def test_manager_saves_an_internal_vendor_change_request(self):
        at, api = self.app("manager")
        api.ask = lambda *args, **kw: {"agent":"Facilities Assistant", "reply":"Open for review.",
                                        "source":"records", "workspace_view":"review_vendor_proposals"}
        api.vendor_proposals = lambda: [
            {"id":"DEMO-CONTRACT", "title":"Fictional agreement", "vendor_name":"Cedar Peak",
             "work_order":"WO-DEMO-1", "status":"pending_review", "intake_kind":"contract_draft", "has_pdf":True}]
        review = {"revision": "a"*64, "comments": []}
        api.vendor_proposal_review = lambda ident: review
        calls = []
        def save(ident, revision, action, comment):
            calls.append((ident, revision, action, comment))
            review["comments"] = [{"action":action,"comment":comment,"reviewer":"manager",
                                   "created_at":"2026-12-19 12:00:00"}]
        api.save_vendor_proposal_review = save
        at.chat_input[0].set_value("Show pending proposals").run()
        at.button(key="proposal-review-DEMO-CONTRACT").click().run()
        next(s for s in at.selectbox if s.label == "Review action").set_value("request_changes")
        next(t for t in at.text_area if t.label == "Review comment").set_value("Confirm the agreement term.")
        self.click(at, "Save internal review")
        self.assertFalse(at.exception)
        self.assertEqual(calls, [("DEMO-CONTRACT", "a"*64, "request_changes", "Confirm the agreement term.")])
        self.assertTrue(any(x.value == "Confirm the agreement term." for x in at.text))
        self.assertFalse(api.decisions or api.invoice_decisions or api.posts)

    def test_manager_contract_inventory_previews_selected_pdf_beside_chat(self):
        at, api = self.app("manager")
        docs = [{"title":"HVAC agreement","vendor_name":"Cedar Peak Mechanical","document_id":"DEMO-HVAC-2026"},
                {"title":"Elevator agreement","vendor_name":"Harborline Elevator Services","document_id":"DEMO-ELEV-2026"}]
        api.ask = lambda *args, **kwargs: {"agent":"Contract Specialist","reply":"I found 2 contracts.",
                                           "source":"records","workspace_view":"contract_inventory","contracts":docs}
        fetched = []
        api.contract_pdf = lambda ident: fetched.append(ident) or b"%PDF-1.4\n"
        at.chat_input[0].set_value("List all contracts").run()
        self.assertFalse(at.exception)
        self.assertEqual(fetched, [])
        self.assertFalse(any(item.value == "HVAC agreement" for item in at.subheader))
        self.assertTrue(any(c.value == "Cedar Peak Mechanical" for c in at.caption))
        self.assertTrue(any(c.value == "Harborline Elevator Services" for c in at.caption))
        at.button(key="inventory-pdf-1-DEMO-HVAC-2026").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(fetched, ["DEMO-HVAC-2026"])
        self.assertTrue(at.chat_input)
        self.assertTrue(any(item.value == "HVAC agreement" for item in at.subheader))
        self.assertTrue(any("Download original PDF" in str(item.proto) for item in at.get("download_button")))
        self.assertEqual(api.decisions, [])
        self.assertEqual(api.posts, [])

    def test_employee_can_choose_a_status_match_without_leaving_chat(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        api.ask = lambda *args, **kwargs: {"agent":"Facilities Request Assistant","source":"records",
                                 "reply":"Which request did you mean?", "workspace_view":"employee_status",
                                 "ticket_choices":[{"id":"WO-DEMO-1","location":"Building A","status":"In review"}]}
        at.chat_input[0].set_value("I submitted a ticket two days ago").run()
        self.assertFalse(at.exception)
        self.assertTrue(any(h.value == "Your requests" for h in at.subheader))
        self.click(at, "Open request")
        self.assertEqual(at.session_state["chat-ticket"], "WO-DEMO-1")
        self.assertEqual(api.posts, [])

    def test_explicit_ticket_lookup_moves_conversation_and_side_panel(self):
        at, api = self.app("manager")
        self.navigate(at, "Specialist chat")
        api.tickets = lambda: [
            {"id": "WO-DEMO-1", "description": "First fictional request"},
            {"id": "WO-DEMO-2", "description": "Second fictional request", "location": "Building B"},
        ]
        at.run()
        original = api.ask
        def resolve(ticket_id, message, specialty, use_gemini, history, **kwargs):
            result = original(ticket_id, message, specialty, use_gemini, history, **kwargs)
            if "WO-DEMO-2" in message:
                result["ticket_context"] = "WO-DEMO-2"
                result["evidence"] = [{"specialist": "Maintenance", "label": "Location", "value": "Building B"}]
            return result
        api.ask = resolve
        at.chat_input[0].set_value("What is the status of WO-DEMO-2?").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["chat-ticket"], "WO-DEMO-2")
        self.assertTrue(any(x.label == "Evidence from the latest reply" for x in at.expander))
        at.chat_input[0].set_value("What happens next?").run()
        self.assertFalse(at.exception)
        self.assertEqual(api.chats[-1][0], "WO-DEMO-2")
        self.assertEqual(api.chats[-1][4], ["What is the status of WO-DEMO-2?"])
        self.assertEqual(api.decisions, [])

    def test_chat_requests_gemini_automatically_and_labels_fallback(self):
        at, api = self.app("employee")
        self.navigate(at, "Specialist chat")
        self.assertFalse(at.toggle)
        original_ask = api.ask
        def fallback(*args, **kwargs):
            original_ask(*args, **kwargs)
            return {"reply": "Result from the saved ticket.", "source": "records",
                    "agent": "Facilities Assistant", "model_status": "model_unavailable"}
        api.ask = fallback
        at.chat_input[0].set_value("What is the status of my request?").run()
        self.assertFalse(at.exception)
        self.assertEqual([(row[3], row[4]) for row in api.chats], [(True, [])])
        self.assertTrue(any("Saved records" in caption.value and "unavailable" in caption.value
                            for caption in at.caption))



if __name__ == "__main__":
    unittest.main()
