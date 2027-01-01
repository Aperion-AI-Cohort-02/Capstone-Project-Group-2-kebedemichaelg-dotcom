"""Facilities Layout B. All reads and writes go through api_client."""
from __future__ import annotations

from datetime import date
import re

import streamlit as st

from api_client import APIClient, APIError
from approval_app import approval_page, render_decision, stage_invoice, stage_ticket
from dashboard import dashboard_page
from theme import apply_theme, priority_overview, ticket_overview

st.set_page_config(page_title="Facilities Assistant", page_icon="🛠️", layout="wide", initial_sidebar_state="collapsed")
apply_theme()

TICKET_STATUS = {
    "new_request": "New request",
    "diagnosis_to_schedule": "Diagnostic visit to schedule",
    "awaiting_quote": "Waiting for a quote",
    "quote_received": "Quote received; work still open",
    "paused_for_approval": "Open - waiting for manager review",
    "in_progress": "In Progress",
    "approved_diagnosis_pending": "Diagnostic visit approved; not booked",
    "approved_followup_pending": "Review approved; work still open",
    "work_verified": "Work verified",
    "closed": "Closed",
    "rejected": "Rejected",
}


def login():
    with st.container(key="portal_signin"):
        st.title("Facilities Assistant")
        st.subheader("Sign in")
        with st.form("sign_in", clear_on_submit=True, border=True):
            username = st.text_input("Username", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary")
        with st.expander("First-time staff setup"):
            with st.form("staff_setup", clear_on_submit=True):
                setup_code = st.text_input("One-time setup code", type="password")
                new_password = st.text_input("Choose a password (15 characters or more)", type="password", autocomplete="new-password")
                activate = st.form_submit_button("Activate staff account")
        if activate:
            setup_client = APIClient()
            try:
                setup_client.activate_staff(setup_code.strip(), new_password)
                st.success("Account activated. Sign in with your username and new password.")
            except APIError as exc:
                st.error(str(exc))
            finally:
                setup_client.close()
        with st.expander("Recover an existing account"):
            with st.form("staff_recovery",clear_on_submit=True):
                recovery_code=st.text_input("One-time recovery code", type="password")
                recovery_password=st.text_input("New password (15 characters or more)",type="password")
                recover=st.form_submit_button("Reset password")
            if recover:
                recovery_client=APIClient()
                try:
                    recovery_client.recover_password(recovery_code.strip(),recovery_password)
                    st.success("Password changed. Sign in again.")
                except APIError as exc:
                    st.error(str(exc))
                finally:
                    recovery_client.close()
    if submitted:
        client = APIClient()
        try:
            client.sign_in(username.strip(), password)
        except APIError:
            client.close()
            raise
        st.session_state["api"] = client
        st.session_state["next_page"] = "Specialist chat"
        st.rerun()


def clear_session(client):
    client.close()
    st.session_state.clear()


def success(message):
    st.session_state["notice"] = message
    st.rerun()


def ticket_label(ticket):
    headline = ticket.get("description") or ticket["id"]
    return headline.removeprefix("Fictional practice: ")[:68] + " (" + ticket["id"] + ")"


def choose_ticket(tickets, key):
    if not tickets:
        st.info("There are no work orders to show.")
        return None
    lookup = {row["id"]: row for row in tickets}
    ident = st.selectbox("Work order", tuple(lookup), format_func=lambda id_: ticket_label(lookup[id_]), key=key)
    return lookup[ident]


def ticket_panel(ticket):
    st.write("Status: " + TICKET_STATUS.get(ticket.get("status"), ticket.get("status", "Unknown")))
    if ticket.get("linked_report"):
        st.info("This report is linked to the primary work order. Your own ticket continues to receive status updates.")
    if ticket.get("recurring_report"):
        st.info("Recurring fault: a new work order with previous history retained.")
    if ticket.get("relationship_review_pending"):
        st.info("Facilities will review whether this report relates to another work order.")
    if ticket.get("location"):
        st.text(ticket["location"])
    if ticket.get("description"):
        st.text(ticket["description"])
    if ticket.get("routing_reason"):
        st.text(ticket["routing_reason"])
    review = ticket.get("review") or {}
    for fact in review.get("findings", []):
        st.caption(fact["label"])
        st.text(fact["value"])
    for item in review.get("invoice_links", []):
        st.caption("Linked invoice: " + item["id"])


def intake_page(api, *, in_chat=False):
    catalog = api.catalog()
    buildings = catalog.get("buildings", {})
    if not buildings:
        st.info("No facilities are available.")
        return
    draft = st.session_state.get("chat_ticket_draft", {}) if in_chat else {}
    key = f"chat-draft-{st.session_state.get('chat_draft_revision', 0)}" if in_chat else "intake"
    def choice(label, options, suggested, format_func, widget):
        options = tuple(options)
        index = options.index(suggested) if suggested in options else None if in_chat or not options else 0
        return st.selectbox(label, options, index=index, format_func=format_func,
                            disabled=not options, key=f"{key}-{widget}")

    building = choice("Building", buildings, draft.get("building"), lambda k: buildings[k]["label"], "building")
    issues = buildings[building]["issues"] if building else {}
    category_suggestion = draft.get("category") if building == draft.get("building") else None
    category = choice("Issue type", issues, category_suggestion, catalog["issue_labels"].get, f"issue-{building}")
    places = issues.get(category, {})
    place_suggestion = draft.get("location_id") if category == category_suggestion else None
    location = choice("Room or equipment", places, place_suggestion, places.get, f"loc-{building}-{category}")
    photo = (st.file_uploader("Attach a fictional photo (optional)", type=["jpg", "jpeg", "png"],
                              key=f"draft-photo-{st.session_state.get('chat_photo_revision', 0)}",
                              help="One JPG or PNG under 1.5 MB. Saved only when you submit. Internal only; avoid faces, badges and private documents.")
             if in_chat else None)
    photo_too_large = photo is not None and photo.size > 1_500_000
    if photo_too_large:
        st.warning("Choose a photo under 1.5 MB.")
    with st.container(key="ticket_description"):
        description = st.text_area("Describe the issue", value=draft.get("description", ""), height=184,
                                   max_chars=2000, key=f"{key}-description",
                                   placeholder="Example: The air handler in Room 204 is blowing warm air.")
    disabled = photo_too_large or not (building and category and location)
    if not (building and category and location):
        st.caption("To submit, confirm the building, issue type, and room or equipment.")
    submitted = st.button("Submit request" if in_chat else "Submit this request",
                          type="primary", disabled=disabled)
    if submitted:
        if len(description.strip()) < 8:
            st.warning("Describe the issue before submitting.")
            return
        values = (building, category, location, description)
        extra={"photo":photo.getvalue()} if photo else {}
        if isinstance(api,APIClient):
            from uuid import uuid4
            extra["request_id"]=st.session_state.setdefault("manual_submission_id",uuid4().hex)
        saved=api.submit_ticket(*values,**extra)
        st.session_state.pop("manual_submission_id",None)
        if in_chat:
            st.session_state.pop("chat_intake_open", None)
            st.session_state.pop("chat_ticket_draft", None)
            st.session_state["chat_draft_revision"] = st.session_state.get("chat_draft_revision", 0) + 1
            st.session_state["chat_photo_revision"] = st.session_state.get("chat_photo_revision", 0) + 1
        success(("Already submitted: " if saved.get("already_submitted") else "Request saved: ") + saved["id"])


def reset_chat_intake():
    for key in ("chat_ticket_draft", "chat_waiting_for_issue", "chat_intake_open", "chat_intake_answered",
                "chat_intake_prompted", "chat_duplicate_ack"):
        st.session_state.pop(key, None)
    st.session_state["chat_draft_revision"] = st.session_state.get("chat_draft_revision", 0) + 1
    st.session_state["chat_photo_revision"] = st.session_state.get("chat_photo_revision", 0) + 1


_DRAFT_ACTION = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+|help me\s+|i want to\s+)*"
    r"(?:(?:confirm and )?(?:submit|file|send|open|start)(?:\s+(?:a|my|this|the|new|another))*"
    r"(?:\s+(?:ticket|request|work order))?|is (?:the |this )?draft ready|is it ready|can i submit)[.!?]*$",
    re.I,
)
_RESUME_DRAFT = re.compile(
    r"^(?:(?:can|could) you (?:help me )?(?:with |to )?)?"
    r"(?:continue|resume|show|review|where (?:were|did) we (?:leave off|stop))"
    r"(?: (?:the |my |this |where we left off ?)?(?:draft|report|request|conversation|ticket))?[.!?]*$",
    re.I,
)
_REPLACE_REPORT = re.compile(r"^(?:replace|correct|rewrite) (?:the )?(?:report|description)(?: with| to)?\s*:\s*", re.I)
_LOCATION_CORRECTION = re.compile(
    r"^(?:(?:actually|correction)[,:]?\s*(?:(?:it's|it is)\s+(?:in\s+)?)?|"
    r"(?:change|correct) (?:the )?(?:room|suite|location) to\s+)((?:room|suite)\s+\d+[a-z]?)\b[.!]?$",
    re.I,
)
_ROOM_TEXT = re.compile(r"\b(?:room|suite)\s+\d+[a-z]?\b", re.I)


def restore_employee_chat(api):
    if not hasattr(api, "chat_memory"):
        return
    previous = st.session_state.get("chat_memory_revision")
    snapshot = api.chat_memory()
    revision = snapshot["revision"]
    if previous == revision:
        return
    st.session_state["chat_memory_revision"] = revision
    if previous is not None or snapshot.get("draft_expired"):
        reset_chat_intake()
        st.session_state.get("threads", {}).pop(None, None)
        st.session_state.get("opted_history", {}).pop(None, None)
        st.session_state.pop("chat_memory_restored", None)
    if snapshot.get("draft_expired"):
        st.session_state["chat_memory_notice"] = "Your draft expired. No ticket was submitted."
    if snapshot["draft"]:
        try:
            st.session_state["chat_ticket_draft"] = api.draft_ticket(snapshot["draft"], False)
        except APIError as exc:
            if exc.status == 401:
                raise
            st.session_state["chat_waiting_for_issue"] = True
        st.session_state["chat_intake_open"] = True
    if snapshot["draft"]:
        st.session_state["chat_memory_restored"] = True


def save_employee_chat(api):
    if "chat_memory_revision" not in st.session_state:
        return
    desc = (st.session_state.get("chat_ticket_draft") or {}).get("description")
    try:
        result = api.save_chat_memory(st.session_state["chat_memory_revision"], [], desc, False)
    except APIError as exc:
        if exc.status == 401:
            raise
        st.session_state["chat_memory_notice"] = ("The draft expired or changed in another tab. This tab did not overwrite it."
            if exc.status == 409 else "The draft could not be saved. Your submitted tickets are separate.")
    else:
        st.session_state["chat_memory_revision"] = result["revision"]


REPORT_HELP_REPLY = "Sure, I can help you report it right here. What's going on?"
_REPORT_HELP_CANDIDATE = re.compile(
    r"\b(?:help|how|where|steps|trying|want|need)\b.{0,70}\b"
    r"(?:report|submit|file|log|open|create|start)\b", re.I)
_START_REPORT = re.compile(
    r"^(?:(?:i(?:'m| am) (?:trying|looking) to|i (?:want|need|would like) to|i'd like to|"
    r"(?:(?:can|could|would) you )?(?:please )?help me(?: to)?|please)\s+)?"
    r"(?:(?:submit|file|open|start|report|create|log)\s+(?:a |an |the |new |another |my |facilities |maintenance )*"
    r"(?:ticket|request|issue|problem|work order)|(?:report|submit)\s+something)[.!?]*$", re.I)
_NEW_REPORT = re.compile(
    r"^(?:(?:(?:can|could|would) you )?(?:please )?(?:help me (?:to )?)?|"
    r"(?:i (?:want|need|would like|am trying) to|i(?:'d like|'m trying) to)\s+)"
    r"(?:(?:submit|file|open|start|report|create|log)\s+(?:an?\s+)?(?:new|another)\s+"
    r"(?:(?:facilities|maintenance)\s+)?(?:ticket|request|issue|problem|work order)|"
    r"i have (?:a new|another) (?:issue|problem) to report)[.!?]*$", re.I)
_IT_TOPIC = re.compile(r"\b(?:computer|laptop|desktop computer|printer|wi-?fi|software|email login|password reset)\b", re.I)
_OTHER_DEPT = re.compile(r"\b(?:payroll|paycheck|vacation balance|employee benefits|expense reimbursement)\b", re.I)
_SIDE_QUESTION = re.compile(r"^(?:also[\s,]+|by the way[\s,]+)?(?:who|what|where|when|why|how|"
                            r"can (?:i|you)|could (?:i|you)|should i|do (?:i|you)|is (?:it|there)|"
                            r"i (?:want|need|would like) to (?:know|check|ask))\b", re.I)
_DRAFT_DETAIL = re.compile(
    r"\b(?:building|room|suite|floor|wing|started|happened|since|this morning|yesterday|"
    r"air handler|hvac|a[./-]?c|air[- ]condition(?:er|ing)|sink|faucet|door|elevator|light|thermostat|access card|leak\w*|"
    r"broken|flicker\w*|sparking|too (?:hot|cold)|no (?:heat|cooling)|not working)\b|"
    r"^(?:actually|correction|it(?:'s| is| keeps| was)|still|the same)\b", re.I)


# This is only a conservative guard against mixing clear, separate issues.
# The backend still determines the location, category, and submission eligibility.
_DISTINCT_DRAFT_CUES = {
    "hvac": r"\b(?:hvac|a[./-]?c|air[- ]condition(?:er|ing)|thermostat|air handler|too hot|too cold|"
            r"(?:office|room|workspace) (?:is|feels) (?:freezing|boiling|stuffy))\b",
    "plumbing": r"\b(?:sink|faucet|toilet|drain|plumbing|(?:water|burst) pipe|water\s+leak\w*)\b",
    "electrical": r"\b(?:outlet|breaker|electrical|wiring|power outage|power socket|"
                  r"spark(?:s|ing)|(?:lights? (?:is |are |keeps? )?flicker(?:s|ing)?))\b",
    "building": r"\b(?:(?:door|window|lock) (?:is |has )?(?:broken|stuck|jammed)|"
                r"(?:door|window) won.t (?:open|close|lock)|locked out|lost (?:my |the )?(?:office )?key)\b",
    "elevator": r"\b(?:elevator|lift) (?:is |has |keeps? )?(?:broken|stuck|"
                r"not working|not moving|stopping|won.t (?:open|move))\b",
    "generator": r"\b(?:generator|standby power|backup power) "
                 r"(?:is |has |keeps? )?(?:not working|not starting|failed|won.t start)\b",
    "pest": r"\b(?:pest infestation|rodents|mice|roaches|cockroaches)\b",
    "inspections": r"\b(?:sprinkler|fire alarm) (?:is |has )?(?:failing|failed|"
                   r"not working|leaking|going off)\b",
}
_DRAFT_EXPLICIT_FAULT = re.compile(
    r"\b(?:too (?:hot|cold)|uncomfortable|freezing|boiling|stuffy|"
    r"leak(?:s|ing)?|drip(?:s|ping)?|clogg(?:ed|ing)|overflow(?:s|ing)?|"
    r"broken|failed|(?:not|isn['’]t|aren['’]t|won['’]t) (?:working|starting|moving|heating|cooling|work|start|move|heat|cool)|stuck|"
    r"won.t (?:open|move|close|lock|start)|flicker(?:s|ing)?|spark(?:s|ing)|"
    r"burn(?:ing|t)?|smoke|jammed|locked out|lost|power outage|infestation|"
    r"roaches|cockroaches|mice|rodents|going off)\b", re.I)
_DRAFT_HYPOTHETICAL = re.compile(r"^\s*(?:what if|suppose|imagine|hypothetically|for example)\b", re.I)
_SHORT_LOCATION = re.compile(r"([a-z]|\d{1,6}[a-z]?)[.!]?", re.I)
_NAMED_ROOM = re.compile(r"\b(room|suite)\s+([0-9]+[a-z]?)\b", re.I)


def _clear_draft_categories(text):
    return {category for category, cue in _DISTINCT_DRAFT_CUES.items()
            if re.search(cue, text, re.I)}


def _draft_location_detail(api, message, previous):
    """Expand a short location answer only while an existing draft needs a location."""
    # Normalize written location identifiers before deciding whether a reply
    # answers the active draft, while keeping the employee's displayed turn.
    if previous:
        message = re.sub(r"\b(room|suite|office)\s*[-#]?\s*(\d+[a-z]?)\b",
                         r"\1 \2", message, flags=re.I)
    match = _SHORT_LOCATION.fullmatch(message.strip())
    if not previous or previous.get("location_id") or not match:
        return message, None
    token = match.group(1).casefold()
    buildings = api.catalog().get("buildings", {})
    building = previous.get("building")
    category = previous.get("category")
    possible_buildings = [info for key, info in buildings.items() if not building or key == building]
    room_kinds = {
        kind.title() for info in possible_buildings
        for name, assets in info.get("issues", {}).items()
        if not category or name == category
        for label in assets.values()
        for kind, number in _NAMED_ROOM.findall(label)
        if number.casefold() == token
    }
    is_building = not building and token in buildings
    if is_building and not token.isalpha() and (room_kinds or not previous.get("room_already_reported")):
        return message, f"Is {token.upper()} the building number or the room number?"
    if is_building:
        return f"Building {token.upper()}", None
    if token.isalpha() or previous.get("room_already_reported"):
        return message, None
    if len(room_kinds) > 1:
        return message, f"Do you mean Room {token.upper()} or Suite {token.upper()}?"
    kind = next(iter(room_kinds), "Room")
    return f"{kind} {token.upper()}", None


def _separate_issue_reply(api, message, previous):
    existing = ({previous["category"]} if previous.get("category") else
                _clear_draft_categories(previous.get("description", "")))
    if (not existing or _DRAFT_HYPOTHETICAL.search(message) or
            not _DRAFT_EXPLICIT_FAULT.search(message) or
            not (_clear_draft_categories(message) - existing)):
        return None
    # Only fetch safety guidance: this endpoint neither persists a draft nor submits a ticket.
    try:
        guidance = api.draft_ticket(message, False).get("immediate_guidance", "")
    except APIError as exc:
        if exc.status == 401:
            raise
        guidance = ""
    return (f"{guidance} " if guidance else "") + (
        "That sounds like a separate Facilities issue, so I left your current draft unchanged. "
        "Would you like to finish it or discard it before starting another report?")


def intake_side_reply(api, message, previous, history=(), *, force_side=False):
    """Only an apparent detail reaches the draft merger; other turns leave it untouched."""
    text = message.strip().replace("’", "'")
    if _REPLACE_REPORT.match(text) or _LOCATION_CORRECTION.fullmatch(text):
        return None
    if _NEW_REPORT.fullmatch(text) and previous:
        return ("You already have an unsent draft. Would you like to finish it, "
                "or discard it and start a new report?")
    if _START_REPORT.fullmatch(text) or _NEW_REPORT.fullmatch(text):
        return REPORT_HELP_REPLY
    if _IT_TOPIC.search(text) and not _DRAFT_DETAIL.search(text):
        return "IT support is the right place for your work computer question."
    if _OTHER_DEPT.search(text) and not _DRAFT_DETAIL.search(text):
        return "That's outside Facilities. Your HR or payroll team can help with that."
    if previous:
        different_issue = _separate_issue_reply(api, text, previous)
        if different_issue:
            return different_issue
    if (_IT_TOPIC.search(text) or _OTHER_DEPT.search(text)) and _DRAFT_DETAIL.search(text):
        return "I see more than one topic here. What part should I add to the Facilities draft?"
    answer_only = (force_side or _SIDE_QUESTION.search(text) or text.endswith("?") or _REPORT_HELP_CANDIDATE.search(text)
                   or (previous and not _DRAFT_DETAIL.search(text)))
    if not answer_only:
        return None
    try:
        reply = api.ask(None, text, "auto", True, list(history), True)
    except APIError as exc:
        if exc.status == 401:
            raise
        return "I couldn't answer that just now. What do you need help with?"
    if reply.get("start_intake"):
        return REPORT_HELP_REPLY
    if not reply.get("draft") and reply.get("reply"):
        return reply["reply"]
    return "Of course. What do you need help with?"


_CONTINUE_DUPLICATE = re.compile(
    r"^(?:please\s+)?(?:continue|proceed|go ahead)(?:\s+(?:with|as))?\s+"
    r"(?:(?:a|the|this)\s+)?new\s+(?:ticket|request|report|work order)[.!]?$", re.I)
_REVIEW_DUPLICATE = re.compile(
    r"^(?:(?:please\s+)?(?:view|open|check|show(?: me)?|look up|use)\s+(?:the\s+)?)?"
    r"((?:WO|RT)-[A-Z0-9-]+)[.!?]?$", re.I)
_DRAFT_SITE = re.compile(r"\bbuilding\s+(?:[a-z]|\d{1,6})\b", re.I)
_DRAFT_REPORTED_PLACE = re.compile(r"\b(?:room|suite|office)\s+\d+[a-z]?\b", re.I)
_PICK_SITE = re.compile(r"^(?:(?:actually|correction)[,:]?\s*)?(building\s+(?:[a-z]|\d{1,6}))[.!]?$", re.I)


def _duplicate_ack_key(draft):
    resolution = draft.get("resolution") or {}
    return tuple(draft.get(key) for key in ("description", "building", "category", "location_id")) + (
        tuple(option.get("id") for option in resolution.get("choices", ())),
    )


def _duplicate_is_blocking(draft):
    resolution = draft.get("resolution") or {}
    return (resolution.get("kind") == "possible_duplicate" and resolution.get("blocks")
            and st.session_state.get("chat_duplicate_ack") != _duplicate_ack_key(draft))


def _draft_evidence_message(text, thread, api):
    thread.append(("assistant", "Facilities Request Assistant", text))
    st.session_state["chat_intake_answered"] = True
    save_employee_chat(api)
    st.rerun()


def _show_existing_employee_request(api, ident, thread):
    try:
        row = api.ticket(ident)
    except APIError as exc:
        if exc.status == 401:
            raise
        _draft_evidence_message("I couldn't verify that ticket under your sign-in. Your draft is still unsent.",
                                thread, api)
    status = TICKET_STATUS.get(row.get("status"), str(row.get("status") or "Status not recorded").replace("_", " "))
    note = f"Work order {row['id']}: {status}."
    if row.get("location"):
        note += f" Location: {row['location']}."
    _draft_evidence_message(note + " Your draft is still unsent.", thread, api)


def _accept_new_employee_request(draft, thread, api):
    st.session_state["chat_duplicate_ack"] = _duplicate_ack_key(draft)
    _draft_evidence_message("I'll keep it separate. Review the new request below; it hasn't been submitted.",
                            thread, api)


def _apply_employee_location_choice(draft, asset_id, choices, thread, api):
    label = choices.get(asset_id)
    if not label:
        _draft_evidence_message("That location is no longer in the directory. Please tell me the correct location.",
                                thread, api)
    description = _DRAFT_REPORTED_PLACE.sub(label, draft["description"], count=1)
    # Remove conflicting room/suite/office mentions from subsequent clauses only when
    # this catalog alternative was explicitly chosen by the employee.
    first = description.find(label)
    if first >= 0:
        end = first + len(label)
        description = description[:end] + _DRAFT_REPORTED_PLACE.sub("", description[end:])
    if len(description) > 500:
        _draft_evidence_message("That correction would make the draft too long. Please give me a shorter description.",
                                thread, api)
    try:
        updated = api.draft_ticket(description, True)
    except APIError as exc:
        if exc.status == 401:
            raise
        _draft_evidence_message("I couldn't validate that location. I left your draft unchanged.", thread, api)
    if updated.get("location_id") != asset_id:
        _draft_evidence_message("I couldn't verify that location for this draft. I left your draft unchanged.",
                                thread, api)
    st.session_state["chat_ticket_draft"] = updated
    st.session_state.pop("chat_duplicate_ack", None)
    st.session_state.pop("chat_intake_answered", None)
    thread.append(("user", None, f"Use {label}"))
    save_employee_chat(api)
    st.rerun()


def draft_followup(draft, building, category_label, room, choices):
    if not draft:
        return REPORT_HELP_REPLY
    resolution = draft.get("resolution") or {}
    if resolution.get("kind") in {"location_mismatch", "multiple_issue_types"} or _duplicate_is_blocking(draft):
        return " ".join(resolution[key] for key in ("summary", "next_question") if resolution.get(key))
    if not building and draft.get("room_already_reported"):
        return "Which building is that in?"
    if draft.get("access_issue") and not building:
        return "Which building and office are you locked out of?"
    if not building:
        return "Which building and room is this happening in?"
    if not category_label:
        return "What equipment or type of issue is it?"
    if not room:
        reported = list(dict.fromkeys(label.title() for label in _ROOM_TEXT.findall(draft["description"])))
        if reported or draft.get("access_location_unconfirmed"):
            options = ", ".join(list(dict.fromkeys(choices.values()))[:3])
            found = f" The directory lists {options} for this issue." if options else ""
            if len(reported) == 1:
                return (f"I couldn't match {reported[0]} in {building['label']}'s {category_label} directory."
                        f"{found} Could you double-check the room or building?")
            if reported:
                return f"I have more than one room from your report.{found} Which one is affected?"
            return f"I couldn't match that office in {building['label']}.{found} Could you double-check the office or building?"
        return "Which office or door is affected?" if draft.get("access_issue") else "Which room or area in that building?"
    return "Take a look at what I'll submit below. Tell me if anything needs changing."


def chat_intake(api, composer, transcript, thread):
    previous = st.session_state.get("chat_ticket_draft") or {}
    waiting = st.session_state.get("chat_waiting_for_issue", False)
    with composer:
        attach, entry = st.columns([1, 4], gap="small", vertical_alignment="bottom")
        with attach, st.popover("Attach photo"):
            photo = st.file_uploader("JPG or PNG · Up to 1.5 MB", type=["jpg", "jpeg", "png"], max_upload_size=2,
                                     key=f"draft-photo-{st.session_state.get('chat_photo_revision', 0)}",
                                     help="Optional. Saved only when you confirm the ticket. Internal only; avoid faces, badges and private documents.")
        with entry:
            message = st.chat_input("Add or correct a ticket detail" if previous else "Describe the issue in your own words",
                                    key="chat-intake-message", max_chars=500)
        if photo is not None:
            st.caption("Photo ready to attach when you confirm." if photo.size <= 1_500_000 else
                       "This photo is too large. Choose one under 1.5 MB.")
    notice = None
    if message:
        st.session_state.pop("chat_intake_answered", None)
        thread.append(("user", None, message))
        if re.fullmatch(r"(?:please\s+)?(?:discard|cancel)\s+(?:this|the|my)\s+draft[.!]?", message.strip(), re.I):
            reset_chat_intake()
            thread.append(("assistant", "Facilities Request Assistant", "I discarded the draft. No ticket was submitted."))
            save_employee_chat(api)
            st.rerun()
        if ((previous.get("resolution") or {}).get("kind") == "multiple_issue_types"
                and not _REPLACE_REPORT.match(message.strip())):
            _draft_evidence_message(
                "I haven't added that to the mixed draft. Use ‘Discard draft and start fresh’ below "
                "to report one issue. Your saved tickets won’t change.", thread, api)
        if _duplicate_is_blocking(previous):
            if _CONTINUE_DUPLICATE.fullmatch(message.strip()):
                _accept_new_employee_request(previous, thread, api)
            selected_existing = _REVIEW_DUPLICATE.fullmatch(message.strip())
            if selected_existing:
                selected_id = selected_existing.group(1).upper()
                if selected_id in {x["id"] for x in previous["resolution"]["choices"]}:
                    _show_existing_employee_request(api, selected_id, thread)
        if (not _NEW_REPORT.fullmatch(message.strip()) and
                (_DRAFT_ACTION.fullmatch(message.strip()) or (previous and _RESUME_DRAFT.fullmatch(message.strip())))):
            notice = "Nothing has been sent. Review the current draft before confirming." if previous else None
        else:
            detail, clarification = _draft_location_detail(api, message, previous)
            conversations = st.session_state.setdefault("opted_history", {})
            history = conversations.get(None, [])
            proposal = {}
            if (not clarification and previous and not previous.get("resolution")
                    and not (_REPLACE_REPORT.match(message.strip()) or _LOCATION_CORRECTION.fullmatch(message.strip())
                             or _NEW_REPORT.fullmatch(message.strip()) or _START_REPORT.fullmatch(message.strip())
                             or _IT_TOPIC.search(detail) or _OTHER_DEPT.search(detail)
                             or _DRAFT_HYPOTHETICAL.search(detail))
                    and hasattr(api, "interpret_draft_turn")):
                try:
                    proposal = api.interpret_draft_turn(previous["description"], detail)
                except APIError as exc:
                    if exc.status == 401:
                        raise
            intent = proposal.get("intent")
            safety_or_separate = _separate_issue_reply(api, detail, previous) if intent == "same_report" else None
            resolved = proposal.get("draft") if not safety_or_separate else None
            if resolved:
                st.session_state["chat_ticket_draft"] = resolved
                st.session_state.pop("chat_intake_answered", None)
                save_employee_chat(api)
                st.rerun()
            if intent == "new_report":
                separated = (_separate_issue_reply(api, detail, previous) or
                             "That sounds like a separate issue. I left your current draft as it was. "
                             "Do you want to finish it or start a new report?")
            elif intent == "clarify":
                separated = "Is this another detail about your current draft, or is it a separate issue?"
            elif intent == "question":
                separated = intake_side_reply(api, detail, previous, history, force_side=True)
            else:
                separated = clarification or safety_or_separate or intake_side_reply(api, detail, previous, history)
            if separated:
                conversations[None] = (history + [message])[-4:]
                thread.append(("assistant", "Facilities Request Assistant", separated))
                st.session_state["chat_intake_answered"] = True
                save_employee_chat(api)
                st.rerun()
            prior = previous.get("description", "").strip()
            change = _LOCATION_CORRECTION.fullmatch(message.strip())
            corrected_room = change.group(1) if change else None
            if (not corrected_room and previous.get("building") and previous.get("category")
                    and not previous.get("location_id") and len(set(_ROOM_TEXT.findall(prior.casefold()))) == 1):
                alternate = _ROOM_TEXT.fullmatch(detail.strip().rstrip(".!"))
                if alternate:
                    corrected_room = alternate.group()
            corrected_building = (_PICK_SITE.fullmatch(detail.strip()) if
                                  (previous.get("resolution") or {}).get("kind") == "location_mismatch" else None)
            if corrected_building and prior:
                combined = _DRAFT_SITE.sub(corrected_building.group(1), prior)
            elif corrected_room and prior:
                replace_place = _DRAFT_REPORTED_PLACE if previous.get("access_issue") else _ROOM_TEXT
                combined = replace_place.sub(corrected_room, prior) if replace_place.search(prior) else prior + "\n" + corrected_room
            elif _REPLACE_REPORT.match(message):
                combined = _REPLACE_REPORT.sub("", message, count=1).strip()
            else:
                combined = "\n".join(part for part in (prior, detail.strip()) if part)
            if len(combined) > 500:
                notice = "That would make the draft too long. Send a shorter version beginning with 'Replace the description:' and include the location."
            else:
                try:
                    draft = api.draft_ticket(combined, True)
                except APIError as exc:
                    if exc.status == 401:
                        raise
                    notice = str(exc)
                else:
                    draft["description"] = combined
                    st.session_state["chat_ticket_draft"] = draft
                    if waiting:
                        st.session_state.pop("chat_waiting_for_issue", None)
                        save_employee_chat(api)
                        st.rerun()
        save_employee_chat(api)
    draft = st.session_state.get("chat_ticket_draft") or {}
    catalog = api.catalog() if draft else {}
    label = catalog.get("buildings", {}).get(draft.get("building"), {})
    choices = label.get("issues", {}).get(draft.get("category"), {})
    room = choices.get(draft.get("location_id"))
    category_label = catalog.get("issue_labels", {}).get(draft.get("category"))
    resolution = draft.get("resolution") or {}
    duplicate_blocked = _duplicate_is_blocking(draft)
    mismatch = resolution.get("kind") == "location_mismatch" and resolution.get("blocks")
    ready = bool(label and category_label and room and not mismatch and not duplicate_blocked
                 and len(draft.get("description", "").strip()) >= 8)
    with transcript:
        if message:
            with st.chat_message("user"):
                st.text(message)
        if not st.session_state.get("chat_intake_answered") and (
                message or (thread and thread[-1][0] == "user") or not st.session_state.get("chat_intake_prompted")):
            content = "\n\n".join(part for part in (
                notice,
                draft.get("immediate_guidance"),
                draft_followup(draft, label, category_label, room, choices),
            ) if part)
            thread.append(("assistant", "Facilities Request Assistant", content))
            st.session_state["chat_intake_prompted"] = True
            save_employee_chat(api)
            with st.chat_message("assistant"):
                st.write(content)
        if resolution.get("kind") == "multiple_issue_types":
            with st.container(border=True, key="employee_mixed_draft"):
                st.caption("This draft is unsent. Starting fresh won't change any saved tickets.")
                if st.button("Discard draft and start fresh", key="employee-mixed-discard"):
                    reset_chat_intake()
                    st.session_state["chat_intake_open"] = True
                    st.session_state["chat_waiting_for_issue"] = True
                    _draft_evidence_message("I cleared the unsent draft. What issue would you like to report?",
                                            thread, api)
        if mismatch or duplicate_blocked:
            with st.container(border=True, key="employee_draft_evidence"):
                with st.expander("What I checked"):
                    for item in resolution.get("evidence", []):
                        st.caption(item["source"] + " | " + item["label"])
                        st.text(item["value"])
                for option in resolution.get("choices", []):
                    ident = option["id"]
                    if mismatch and ident in choices and st.button("Use " + option["label"], key=f"employee-resolve-{ident}"):
                        _apply_employee_location_choice(draft, ident, choices, thread, api)
                    if duplicate_blocked and st.button("Check " + option["label"], key=f"employee-duplicate-{ident}"):
                        _show_existing_employee_request(api, ident, thread)
                if duplicate_blocked and st.button("Continue as a new request", key="employee-duplicate-continue"):
                    _accept_new_employee_request(draft, thread, api)
        approval = st.container()
    with approval, st.container(border=ready, key="employee_review"):
        oversize = photo is not None and photo.size > 1_500_000
        if ready:
            st.subheader("Review your request")
            st.text(draft["description"])
            st.caption(" · ".join((label["label"], room, category_label)))
            st.caption("Not submitted.")
            if photo is not None and not oversize:
                st.caption("A photo will be attached on confirmation.")
        if oversize:
            st.warning("Choose a photo under 1.5 MB before confirming.")
        if ready and st.button("Confirm and submit", type="primary", disabled=oversize):
            values = (draft["building"], draft["category"], draft["location_id"], draft["description"])
            extra = {"photo": photo.getvalue()} if photo is not None else {}
            if isinstance(api, APIClient) and st.session_state.get("chat_memory_revision"):
                extra["draft_revision"] = st.session_state["chat_memory_revision"]
            try:
                saved = api.submit_ticket(*values, **extra)
            except APIError as exc:
                if exc.status != 409:
                    raise
                st.session_state["chat_memory_notice"] = str(exc)
                st.rerun()
            text = ("You already submitted that request: " if saved.get("already_submitted") else "Request saved: ")
            thread[:] = [("assistant", "Facilities Request Assistant", text + saved["id"])]
            st.session_state.get("opted_history", {}).pop(None, None)
            st.session_state.pop("chat_memory_restored", None)
            reset_chat_intake()
            save_employee_chat(api)
            st.rerun()
        if ready and st.button("Discard draft"):
            reset_chat_intake()
            thread.append(("assistant", "Facilities Request Assistant", "I discarded the draft. No ticket was submitted."))
            save_employee_chat(api)
            st.rerun()


PANEL_RESULT_VIEWS = {"analytics_evidence", "worklist", "ticket_status_board", "contract_payments", "contract", "employee_status"}


def vendor_proposal_page(api):
    rows = api.vendor_proposals()
    st.caption("Fictional emails only. No company mailbox is connected.")
    pending = [row for row in rows if row["status"] == "pending_review"]
    held = [row for row in rows if row["status"] != "pending_review"]
    if not pending:
        st.info("No matched proposals are pending review.")
    for row in pending:
        st.write(row["title"])
        document_label = {
            "proposal": "Proposal pending review",
            "invoice": "Invoice awaiting evidence check",
            "contract_draft": "Draft agreement for review",
            "contract_claimed_signed": "Signature verification required",
            "correspondence": "Work-order correspondence",
        }.get(row.get("intake_kind"), "Quote pending review")
        st.caption(f'{row["vendor_name"]} | {row["work_order"]} | {document_label}')
        if row.get("specialist") and row.get("next_step"):
            st.text(f'{row["specialist"]}: {row["next_step"]}')
        if note := row.get("note"):
            st.text(note)
        if row["has_pdf"]:
            with st.expander("Document evidence"):
                use_ai = st.checkbox("Let Gemini prioritize checks for this fictional PDF",
                                     value=False, key="proposal-ai-" + row["id"])
                if st.button("Check document evidence", key="proposal-evidence-" + row["id"]):
                    st.session_state["vendor_document_evidence"] = (
                        row["id"], api.analyze_vendor_proposal(row["id"], use_gemini=use_ai))
                saved_evidence = st.session_state.get("vendor_document_evidence")
                if saved_evidence and saved_evidence[0] == row["id"]:
                    evidence = saved_evidence[1]
                    label = ("Gemini prioritized verified checks" if evidence["source"] == "gemini_prioritized"
                             else "Local evidence and review checks")
                    st.caption(label + " | Human review required")
                    for citation in evidence["evidence"]:
                        st.text(f'Page {citation["page"]}: {citation["text"]}')
                    for check in evidence["checks"]:
                        st.text(check)
        if st.button("Review and add comment", key="proposal-review-" + row["id"]):
            opened = api.vendor_proposal_review(row["id"])
            st.session_state["vendor_review_selected"] = (row["id"], opened["revision"])
        selected_review = st.session_state.get("vendor_review_selected")
        if selected_review and selected_review[0] == row["id"]:
            review = api.vendor_proposal_review(row["id"])
            if review["revision"] != selected_review[1]:
                st.warning("This document changed. Open its review again before saving.")
                continue
            st.caption("Internal review only. Comments are not emailed to the vendor.")
            if signature := review.get("signature_review"):
                if signature["status"] == "ready_for_signature_review":
                    st.info("Approved draft linked. Verify the signatures and compare the signed copy before filing.")
                    st.text(signature["draft_title"])
                    st.caption(f'Approval: {signature["approval_reference"]} by {signature["approval_reviewer"]}')
                    if st.button("Load approved draft PDF for comparison", key="signature-draft-" + row["id"]):
                        st.session_state["signature_comparison_pdf"] = (
                            row["id"], signature["draft_revision"], api.vendor_proposal_pdf(signature["draft_id"]))
                    comparison = st.session_state.get("signature_comparison_pdf")
                    if comparison and comparison[:2] == (row["id"], signature["draft_revision"]):
                        st.download_button("Download approved draft PDF", comparison[2], mime="application/pdf",
                                           file_name=signature["draft_id"] + ".pdf",
                                           key="signature-draft-download-" + row["id"])
                elif signature["status"] == "needs_manual_link_review":
                    st.warning("The signed-copy claim could not be linked to a matching draft. Filing is blocked.")
                else:
                    st.warning("No approved draft is on file for this signed-copy claim. Filing is blocked.")
            for entry in review["comments"]:
                label = "Changes requested" if entry["action"] == "request_changes" else "Comment"
                st.caption(f'{label} | {entry["reviewer"]} | {entry["created_at"]} UTC')
                st.text(entry["comment"])
            with st.form("vendor-review-" + row["id"], clear_on_submit=True):
                review_action = st.selectbox("Review action", ("comment", "request_changes"),
                                             format_func=lambda v: {"comment":"Internal comment",
                                                                    "request_changes":"Request changes internally"}[v])
                review_comment = st.text_area("Review comment", max_chars=800)
                save_comment = st.form_submit_button("Save internal review")
            if save_comment and len(review_comment.strip()) >= 3:
                api.save_vendor_proposal_review(row["id"], review["revision"], review_action, review_comment.strip())
                st.rerun()
            elif save_comment:
                st.warning("Enter a short comment before saving.")
            if row.get("intake_kind") == "contract_draft":
                if recorded := review.get("draft_approval"):
                    st.success(f'Fictional approval for signature recorded by {recorded["reviewer"]}.')
                    st.text(recorded["reason"])
                    st.caption(f'Recommended by {recorded["recommended_by"]}. A different manager approved it.')
                elif (review.get("viewer_duty") == "recommend"
                      and not review.get("draft_recommendation")):
                    with st.form("fictional-draft-recommendation-" + row["id"], clear_on_submit=True):
                        reason = st.text_area("Reason for recommending this draft", max_chars=800)
                        confirmed = st.checkbox("I reviewed this exact fictional draft. A different manager must approve.")
                        recommend = st.form_submit_button("Record recommendation for signature")
                    if recommend and confirmed and len(reason.strip()) >= 3:
                        api.recommend_vendor_draft(row["id"], selected_review[1], reason.strip(), confirmed)
                        st.rerun()
                    elif recommend:
                        st.warning("Confirm this draft and enter a reason before recording the recommendation.")
                elif (review.get("viewer_duty") == "approve"
                      and (recommendation := review.get("draft_recommendation"))):
                    st.caption(f'Recommended by {recommendation["reviewer"]}. Facilities Manager approval is required.')
                    st.text(recommendation["reason"])
                    with st.form("fictional-draft-approval-" + row["id"], clear_on_submit=True):
                        reason = st.text_area("Reason for approving this draft", max_chars=800)
                        confirmed = st.checkbox("I reviewed this exact fictional draft. Nothing will be signed or sent.")
                        approve_draft = st.form_submit_button("Record fictional approval for signature")
                    if approve_draft and confirmed and len(reason.strip()) >= 3:
                        api.approve_vendor_draft(row["id"], selected_review[1], reason.strip(), confirmed)
                        st.rerun()
                    elif approve_draft:
                        st.warning("Confirm this draft and enter the reason before recording approval.")
                elif review.get("draft_recommendation"):
                    st.caption("Awaiting Facilities Manager approval.")
                else:
                    st.caption("Awaiting Assistant Manager recommendation.")
        if duplicates := row.get("duplicate_count", 0):
            label = "documents" if row["has_pdf"] else "messages"
            st.caption(f"Duplicate {label} received: {duplicates}. Only one item is shown.")
        if (row["has_pdf"] and row.get("intake_kind", "quote") == "quote"
                and st.button("Preview reply", key="proposal-reply-" + row["id"])):
            st.session_state["vendor_proposal_reply"] = (row["id"], api.vendor_proposal_reply_preview(row["id"]))
        reply = st.session_state.get("vendor_proposal_reply")
        if reply and reply[0] == row["id"]:
            draft = reply[1]
            st.caption("Fictional reply preview. Sending is disabled.")
            st.text("To: " + draft["to"])
            st.text("Subject: " + draft["subject"])
            st.text(draft["body"])
        open_label = {"invoice": "Open invoice PDF", "proposal": "Open proposal PDF",
                      "contract_draft": "Open contract PDF", "contract_claimed_signed": "Open contract PDF",
                      }.get(row.get("intake_kind"), "Open quote PDF")
        if row["has_pdf"] and st.button(open_label, key="proposal-" + row["id"]):
            st.session_state["vendor_proposal_pdf"] = (row["id"], api.vendor_proposal_pdf(row["id"]))
        opened = st.session_state.get("vendor_proposal_pdf")
        if opened and opened[0] == row["id"]:
            st.download_button("Download original fictional PDF", opened[1], file_name=row["id"] + ".pdf",
                               mime="application/pdf", key="proposal-download-" + row["id"])
            try:
                st.pdf(opened[1], height=360, alt="Fictional vendor quote")
            except st.errors.StreamlitAPIException:
                st.caption("Preview unavailable. You can download the verified fictional PDF.")
    if held:
        st.subheader("Needs a check")
        for row in held:
            st.text(row["title"])


MANAGER_CHAT_VIEWS = {
    "review_vendor_proposals": ("Proposals pending review", vendor_proposal_page),
    "review_dashboard": ("Operations summary", lambda api: dashboard_page(api)),
    "review_queue": ("Ticket queue", lambda api: queue(api)),
    "review_service_reports": ("Service reports", lambda api: service_report_page(api, "manager")),
    "review_approvals": ("Approvals", lambda api: approval_page(api)),
    "review_contracts": ("Contract library", lambda api: contract_page(api)),
    "review_invoice_ledger": ("Invoice ledger", lambda api: ledger_page(api)),
    "review_inspections": ("Scheduled inspections", lambda api: inspection_page(api)),
}


def chat_page(api, role):
    if role == "employee":
        restore_employee_chat(api)
    selected = st.session_state.get("chat-ticket")
    active = st.session_state.get("threads", {}).get(selected, [])
    last = next((entry for entry in reversed(active) if entry[0] == "assistant"), None)
    collecting = role == "employee" and st.session_state.get("chat_intake_open")
    show_panel = not collecting and bool(
        selected or st.session_state.get("chat_switch_to") or
        (last and len(last) > 4 and last[4] in (PANEL_RESULT_VIEWS | MANAGER_CHAT_VIEWS.keys())))
    if role == "manager" and last and len(last) > 5 and last[4] == "contract_inventory":
        opened = st.session_state.get("chat_inventory_pdf")
        show_panel = show_panel or bool(opened and any(doc["document_id"] == opened[0] for doc in last[5]))
    show_panel = show_panel and not st.session_state.get("desk_panel_dismissed")
    with st.container(key="desk_workspace"):
        if show_panel:
            with st.container(key="desk_columns"):
                conversation, panel = st.columns(2, gap="medium")
                with conversation:
                    render_chat(api, role, panel)
        else:
            render_chat(api, role, None)


PRIORITY_BADGES = {
    "urgent": ("Urgent · reported safety risk", "red"),
    "attention": ("Needs attention", "orange"),
    "routine": ("Routine", "gray"),
}
DECISION_HELP = {
    "reject": "Close this request without approval. Explain why.",
    "flag": "Keep the request open but pause approval while you gather evidence.",
    "clear_flag": "Remove the saved hold. This does not approve the work.",
    "approve": "Review the exact scope this decision covers before confirming.",
    "reconcile_intent": "A different manager can verify a saved terminal checkpoint. This never reruns the workflow or authorizes new work.",
}


def show_priority_badge(level):
    if level in PRIORITY_BADGES:
        label, color = PRIORITY_BADGES[level]
        st.badge(label, color=color)


def render_ticket_lifecycle(api, selected, role):
    lifecycle = selected.get("lifecycle")
    if not lifecycle:
        return
    actions = lifecycle.get("actions", [])
    ident, revision = selected["id"], lifecycle["revision"]
    st.caption("Ticket lifecycle: " + {"open":"Open", "in_progress":"In Progress", "closed":"Closed"}[lifecycle["status"]])
    report = lifecycle.get("completion")
    if report:
        st.caption("Issue resolution evidence (separate from diagnostic service reports)")
        st.text(report["evidence_ref"] + " | " + report["summary"])
        st.caption("Owner reports resolved" if report["resolved"] else "Owner reports still unresolved")
        if report.get("verified_by"):
            st.caption("Resolution verified by " + report["verified_by"])
    if lifecycle["status"] == "closed":
        st.caption("Closed by " + lifecycle["closed_by"] + ". No vendor work or invoice is authorized by closure.")
    if "report" in actions and role == "employee":
        with st.form(f"lifecycle-report-{ident}-{revision}"):
            ref = st.text_input("Resolution evidence reference", max_chars=100)
            summary = st.text_area("What is the actual condition of the reported issue?", max_chars=800)
            resolved = st.checkbox("The reported issue is resolved (not only diagnosed)")
            submit = st.form_submit_button("Save resolution report for manager verification")
        if submit:
            try:
                api.ticket_lifecycle(ident,"report",revision,resolved=resolved,evidence_ref=ref,summary=summary)
                st.session_state["notice"] = "Resolution report saved. Ticket remains open until separate manager verification and closure."
                st.rerun()
            except APIError as exc:
                st.warning(str(exc))
    if role == "manager":
        for action, title in (("start","Record In Progress"),("verify","Verify actual issue resolution"),("close","Confirm and close ticket")):
            if action not in actions:
                continue
            with st.form(f"lifecycle-{action}-{ident}-{revision}"):
                reason = st.text_area("Reason and supporting evidence", max_chars=500, key=f"reason-{action}-{ident}-{revision}")
                confirm = st.checkbox("I explicitly confirm this recorded action", key=f"confirm-{action}-{ident}-{revision}")
                submit = st.form_submit_button(title)
            if submit:
                if not confirm or not reason.strip():
                    st.warning("Confirm the action and enter a reason.")
                else:
                    try:
                        api.ticket_lifecycle(ident,action,revision,reason=reason)
                        st.session_state["notice"] = title + " saved. No email, work authorization or payment was sent."
                        st.rerun()
                    except APIError as exc:
                        st.warning(str(exc))


def render_context_panel(api, panel, selected, thread, role):
    with panel, st.container(key="desk_stage"):
        # A fresh result remounts the presentation, even while the right pane is open.
        # Leave the key stable for scrolling, expanding evidence, and other local interactions.
        opened_pdf = st.session_state.get("chat_inventory_pdf")
        identity = (
            st.session_state.get("desk_result_revision", 0),
            selected["id"] if selected else None,
            opened_pdf[0] if opened_pdf else None,
        )
        if st.session_state.get("desk_visible_result") != identity:
            st.session_state["desk_visible_result"] = identity
            st.session_state["desk_panel_serial"] = st.session_state.get("desk_panel_serial", 0) + 1
        serial = st.session_state.get("desk_panel_serial", 0)
        # Alternating animation names also covers browsers that reuse the same DOM element.
        motion = "odd" if serial % 2 else "even"
        content = st.container(height=410, border=True, key=f"desk_panel_{motion}_{serial}")
    with content:
        if st.button("Close results", key="desk_close_results"):
            st.session_state["desk_panel_dismissed"] = True
            st.rerun()
        st.caption("WORKSPACE · SAVED RECORDS")
        last = next((entry for entry in reversed(thread) if entry[0] == "assistant"), None)
        if role == "manager" and last and len(last) > 4 and last[4] in MANAGER_CHAT_VIEWS:
            title, render = MANAGER_CHAT_VIEWS[last[4]]
            st.subheader(title)
            render(api)
            return
        if role == "manager" and last and len(last) > 5 and last[4] == "contract_inventory":
            opened = st.session_state.get("chat_inventory_pdf")
            document = next((doc for doc in last[5] if opened and doc["document_id"] == opened[0]), None)
            if document:
                st.subheader(document["title"])
                st.caption(document["vendor_name"])
                st.download_button("Download original PDF", opened[1], file_name=f'{opened[0]}.pdf',
                                   mime="application/pdf", key=f'chat-inventory-download-{opened[0]}')
                try:
                    st.pdf(opened[1], height=410, alt=f'Original contract: {document["title"]}')
                except st.errors.StreamlitAPIException:
                    st.caption("The preview is unavailable. You can still download the verified PDF.")
            return
        if last and len(last) > 5 and last[4] == "contract":
            st.subheader("Contract details")
            for contract in last[5]:
                ident = contract["document_id"]
                st.write(contract["title"])
                st.caption(f'{ident} · Revision {contract["revision"]} · Page 1')
                if contract.get("vendor_name"):
                    st.write(contract["vendor_name"] + " (fictional)")
                st.text(f'Vendor ID {contract["vendor_id"]} | {contract["site"]} | {contract["asset_id"]}')
                st.text(f'{contract["effective_date"]} to {contract["expires_on"]}')
                if contract["schedule"]:
                    st.text(contract["schedule"])
                if st.button("Open original PDF", key=f"chat-pdf-{ident}"):
                    try:
                        st.session_state["chat_open_contract_pdf"] = (ident, api.contract_pdf(ident))
                    except APIError as exc:
                        if exc.status == 401:
                            raise
                        st.warning("The PDF could not be opened.")
                opened = st.session_state.get("chat_open_contract_pdf")
                if opened and opened[0] == ident:
                    st.download_button("Download original PDF", opened[1], file_name=f"{ident}.pdf",
                                       mime="application/pdf", key=f"chat-pdf-download-{ident}")
                    try:
                        st.pdf(opened[1], height=410, alt=f"Original agreement {ident}")
                    except st.errors.StreamlitAPIException:
                        st.caption("The preview is unavailable. Download the verified original to open it.")
                if contract["related_work"]:
                    with st.expander("Related site work · vendor not verified"):
                        for item in contract["related_work"]:
                            st.text(f'{item["id"]}: {item["title"]} · {TICKET_STATUS.get(item["status"], item["status"])}')
                if contract["matched_documents"]:
                    with st.expander("Documents with this vendor ID"):
                        for item in contract["matched_documents"]:
                            st.text(f'{item["kind"]}: {item["id"]} · {item["work_order"]}')
                else:
                    st.caption("No quote, proposal, or invoice verified for this vendor.")
            return
        if last and len(last) > 7 and last[4] == "employee_status":
            st.subheader("Your requests")
            for item in last[7]:
                with st.container(border=True):
                    st.text(item["location"])
                    st.caption(item["id"])
                    st.text(item["status"])
                    if st.button("Open request", key=f'status-open-{item["id"]}'):
                        st.session_state["chat_switch_to"] = item["id"]
                        st.rerun()
            return
        if role == "manager" and last and len(last) > 10 and last[4] == "analytics_evidence":
            evidence = last[10]
            st.subheader(evidence["subject"])
            if evidence.get("end"):
                st.caption((evidence.get("start") or "All recorded dates") + " through " + evidence["end"])
            if "visit_count" in evidence:
                st.markdown("**Verified service visits**")
                if not evidence["visits"]:
                    st.caption("No verified reports matched these filters.")
                for row in evidence["visits"]:
                    with st.expander(f'{row["date"]} | {row["id"]}'):
                        st.text(row["scope"])
                        if st.button("Open linked work order", key="analytics-visit-" + row["id"]):
                            st.session_state["chat_switch_to"] = row["work_order"]
                            st.rerun()
                if evidence["visit_count"] > len(evidence["visits"]):
                    st.caption("Showing the 24 latest matching reports.")
            if "payment_count" in evidence:
                st.markdown("**Recorded simulated payments**")
                if not evidence["payments"]:
                    st.caption("No simulated payments matched these filters.")
                for row in evidence["payments"]:
                    with st.expander(f'{row["date"]} | {row["id"]}'):
                        st.text(money(row["cents"]))
                        if st.button("Open linked work order", key="analytics-payment-" + row["id"]):
                            st.session_state["chat_switch_to"] = row["work_order"]
                            st.rerun()
                if evidence["payment_count"] > len(evidence["payments"]):
                    st.caption("Showing the 24 latest matching payments.")
            if "agreement_count" in evidence:
                st.markdown("**Agreements on file**")
                for ident in evidence["agreements"]:
                    st.text(ident)
            if evidence.get("incomplete"):
                st.caption("Some entries lack a verified link and are excluded.")
            return
        if role == "manager" and last and len(last) > 8 and last[4] == "contract_payments":
            st.subheader("Contract payment status")
            st.caption("Demo invoices only. No real payments are made.")
            for contract in last[8]:
                with st.container(border=True):
                    st.write(contract["title"])
                    st.caption(contract["vendor"] + " | " + contract["contract_id"])
                    if not contract["invoices"]:
                        st.text("No linked invoice in the ledger.")
                    for invoice in contract["invoices"]:
                        st.text(invoice["label"] + " | " + invoice["amount"])
                        st.caption(invoice["id"] + " | " + invoice["work_order"])
                        if invoice.get("paid_date"):
                            st.caption("Simulated payment date: " + invoice["paid_date"])
            return
        if role == "manager" and last and len(last) > 4 and last[4] in {"worklist", "ticket_status_board"}:
            board = last[4] == "ticket_status_board"
            st.subheader("All ticket statuses" if board else "Today's priorities")
            if board:
                st.caption("Ranked by urgency. Closed tickets are shown last.")
            if len(last) > 6 and last[6] is not None:
                priorities = last[6]
                if priorities:
                    (ticket_overview if board else priority_overview)(priorities)
                if not priorities:
                    st.caption("No tickets found." if board else "No actionable items found in the records checked.")
                for index, item in enumerate(priorities, 1):
                    ident = item["work_order"]
                    with st.container(border=True):
                        show_priority_badge(item.get("urgency"))
                        st.caption(f'{index:02d} | {item["priority"]}')
                        st.markdown("**" + ident + "**")
                        st.text(item["title"])
                        st.caption(item["location"])
                        if item.get("possible_shared_fault"):
                            st.caption("Possible shared fault. Compare: " + ", ".join(item["possible_shared_fault"]))
                        if item.get("status"):
                            status = item["status"]
                            st.text("Status: " + TICKET_STATUS.get(status, status.replace("_", " ").capitalize()))
                        if item.get("next_action"):
                            st.markdown("**Next action**")
                            st.text(item["next_action"])
                        with st.expander("Why this matters · Supporting records"):
                            for source in item["evidence"]:
                                st.caption(source["specialist"])
                                st.text(source["value"])
                            if st.button("Open work order", key=f"priority-open-{index}-{ident}"):
                                st.session_state["chat_switch_to"] = ident
                                st.rerun()
            else:
                for item in last[3]:
                    st.caption(item["specialist"] + " | " + item["label"])
                    st.text(item["value"])
            return
        if not selected:
            st.subheader("Nothing open yet")
            st.write("Ask about a ticket or start a request. Its details will appear here.")
            return
        st.subheader("Work order details")
        st.caption(selected["id"])
        show_priority_badge(selected.get("urgency"))
        if selected.get("safety_action"):
            st.warning(selected["safety_action"])
            st.caption("Do not wait for a contract check to address a reported hazard.")
        status = selected.get("status")
        if status:
            st.markdown("**Current status**")
            st.write(TICKET_STATUS.get(status, status))
        render_ticket_lifecycle(api, selected, role)
        if hasattr(api,"ticket_visits"):
            from offline_ticket_visits_review import render_ticket_visits
            render_ticket_visits(api,selected,role)
        if selected.get("location"):
            st.markdown("**Location**")
            st.text(selected["location"])
        if selected.get("description"):
            with st.expander("Original request"):
                st.text(selected["description"])
        try:
            photo = api.ticket_photo(selected["id"])
        except APIError as exc:
            if exc.status == 401:
                raise
            st.caption("Ticket photo is unavailable.")
            photo = None
        if photo:
            from base64 import b64decode
            with st.expander("Attached photo"):
                st.caption("Photo saved with this work order.")
                if st.button("Open attached photo", key=f'open-photo-{selected["id"]}'):
                    try:
                        saved = api.ticket_photo(selected["id"], content=True)
                        if saved:
                            st.image(b64decode(saved["content"], validate=True), caption="Photo from this ticket")
                    except APIError as exc:
                        if exc.status == 401:
                            raise
                        st.warning("This photo could not be opened.")
        evidence = next((entry[3] for entry in reversed(thread)
                         if entry[0] == "assistant" and len(entry) > 3), [])
        if evidence:
            with st.expander("Evidence from the latest reply", expanded=True):
                for item in evidence:
                    st.caption(item["specialist"] + " | " + item["label"])
                    st.text(item["value"])
        else:
            st.caption("Ask a question to see the evidence the specialists checked.")

        review = selected.get("review") or {}
        ticket_id = selected["id"]
        if review.get("revision") and review.get("actions"):
            st.markdown("**Available decisions**")
            st.caption("Review before confirming. A button here does not save a decision.")
            for action in review["actions"]:
                if action["id"] in DECISION_HELP:
                    st.caption(DECISION_HELP[action["id"]])
                st.button(action["label"], key=f"card-{ticket_id}-{action['id']}",
                          on_click=stage_ticket, args=(selected, action["id"], "chat"),
                          kwargs={"rerun": False})
        for invoice_id in dict.fromkeys(row["id"] for row in review.get("invoice_links", []) if row.get("id")):
            if st.button("Prepare a linked invoice decision", key=f"prepare-invoice-{invoice_id}", help=invoice_id):
                rows = api.invoice_ledger(invoice_id)["invoices"]
                invoice = next((row for row in rows if row["id"] == invoice_id and row["work_order"] == ticket_id), None)
                if invoice:
                    stage_invoice(invoice, placement="chat")
                else:
                    st.warning("No matching invoice is available for this work order.")
        draft = st.session_state.get("approval_review", {})
        if draft.get("placement") == "chat" and (draft.get("id") == ticket_id or draft.get("work_order") == ticket_id):
            render_decision(api, draft)


def render_chat(api, role, panel):
    tickets = api.tickets()
    lookup = {row["id"]: row for row in tickets}
    pending = st.session_state.pop("chat_switch_to", None)
    if pending in lookup:
        st.session_state["chat-ticket"] = pending
    selected_id = st.session_state.get("chat-ticket")
    selected = lookup.get(selected_id)
    ticket_id = selected["id"] if selected else None
    specialty = "auto"
    key = ticket_id
    threads = st.session_state.setdefault("threads", {})
    thread = threads.setdefault(key, [])
    if role == "employee" and st.button("Report a new issue", key="employee-new-issue"):
        reset_chat_intake()
        threads.pop(None, None)
        st.session_state.get("opted_history", {}).pop(None, None)
        st.session_state.pop("chat_memory_restored", None)
        st.session_state.pop("chat-ticket", None)
        st.session_state.pop("chat_switch_to", None)
        st.session_state["chat_intake_open"] = True
        st.session_state["chat_waiting_for_issue"] = True
        save_employee_chat(api)
        st.rerun()
    with st.container(border=True, key="desk_chat_shell"):
        transcript = st.container(height=340, border=False, key="chat_transcript", autoscroll=True)
        composer = st.container(key="desk_composer")
    with transcript:
        if role == "employee" and st.session_state.get("chat_memory_restored") and key is None:
            st.caption("Unsubmitted draft restored. Reattach photos if needed.")
        if role == "employee" and (memory_notice := st.session_state.pop("chat_memory_notice", None)):
            st.caption(memory_notice)
        if not thread and role != "employee":
            with st.chat_message("assistant"):
                st.write("What can I help you with today?")
        latest_answer = max((i for i, entry in enumerate(thread) if entry[0] == "assistant"), default=-1)
        for turn_index, (role_name, name, text, *extra) in enumerate(thread):
            with st.chat_message(role_name):
                if name:
                    reply, separator, source = text.rpartition("\n\n")
                    st.caption(f"{name} | {source}" if separator else name)
                    inventory = role == "manager" and len(extra) > 2 and extra[1] == "contract_inventory"
                    if inventory and turn_index == latest_answer:
                        st.text((reply if separator else text).partition("\n\n")[0])
                        for doc in extra[2]:
                            ident = doc["document_id"]
                            label, action = st.columns([3, 1.4], gap="small")
                            with label:
                                st.write(doc["title"])
                                st.caption(doc["vendor_name"])
                            with action:
                                if st.button("View PDF", help=f'Preview {doc["title"]}',
                                             key=f"inventory-pdf-{turn_index}-{ident}"):
                                    try:
                                        st.session_state["chat_inventory_pdf"] = (ident, api.contract_pdf(ident))
                                    except APIError as exc:
                                        if exc.status == 401:
                                            raise
                                        st.warning("I couldn't open that contract PDF.")
                                    else:
                                        st.rerun()
                        st.caption("You can also ask about any contract here.")
                    else:
                        st.text(reply if separator else text)
                    evidence = extra[0] if extra else []
                    if evidence and not (len(extra) > 1 and extra[1] in {"worklist", "ticket_status_board"}):
                        with st.expander("What the specialists checked"):
                            for item in evidence:
                                st.caption(item["specialist"] + " | " + item["label"])
                                st.text(item["value"])
                else:
                    st.text(text)

    if role == "employee" and st.session_state.get("chat_intake_open"):
        chat_intake(api, composer, transcript, thread)
        return
    if ticket_id is not None and role == "manager":
        selected = api.ticket(ticket_id)
    if panel is not None:
        render_context_panel(api, panel, selected, thread, role)
    with composer:
        message = st.chat_input("Ask a question or describe an issue", max_chars=500)
    if message:
        st.session_state.pop("desk_panel_dismissed", None)
        # Exact commands only: Gemini output never enters the decision path.
        command = re.fullmatch(
            r"(?:please\s+)?(approve|reject|hold|flag|clear(?: the)? hold)"
            r"(?:\s+(?:on\s+)?(?:this\s+)?(?:ticket|work order))?[.!]?", message.strip(), re.I)
        if ticket_id is not None and role == "manager" and command:
            verb = command.group(1).casefold()
            action = "clear_flag" if verb.startswith("clear") else "flag" if verb in {"hold", "flag"} else verb
            stage_ticket(api.ticket(ticket_id), only_action=action, placement="chat")
            return
        # These suggestions come from a backend review snapshot, never model text.
        ask_for_options = re.search(
            r"\b(?:(?:show(?: me)?|list|what|which|available|allowed)\b.*\b(?:review |approval |decision )?"
            r"(?:decisions|options|actions|buttons)\b|(?:approval|decision|action)\s+(?:options|buttons)\b)",
            message, re.I)
        if ticket_id is not None and role == "manager" and ask_for_options:
            snapshot = api.ticket(ticket_id)
            review = snapshot.get("review") or {}
            if review.get("actions") and review.get("revision"):
                answer = "These are the decisions currently available on the work-order panel. " + " ".join(
                    action["label"] + ": " + DECISION_HELP.get(action["id"], "Review the details before confirming.")
                    for action in review["actions"])
            else:
                answer = "The backend does not offer a decision on this work order right now."
            threads[key] = (thread + [("user", None, message), ("assistant", "Decision guidance", answer)])[-30:]
            st.rerun()
        opted = st.session_state.setdefault("opted_history", {})
        history = opted.get(key, [])
        with transcript:
            with st.chat_message("user"):
                st.text(message)
            with st.chat_message("assistant"):
                with st.spinner("Checking the records with the specialist...", show_time=True):
                    visible = [{"speaker":row[0], "text":(row[2].rsplit("\n\n", 1)[0] if row[1] else row[2])[:1000]}
                               for row in thread[-6:] if row[0] in {"user","assistant"} and row[2].strip()]
                    recent = next((row for row in reversed(thread) if row[0] == "assistant"), ())
                    pending = recent[9] if role == "manager" and len(recent) > 9 else None
                    result = api.ask(ticket_id, message, specialty, True, history, conversation=visible,
                                     **({"analytics_context": pending} if pending else {}))
        if role == "employee" and (result.get("start_intake") or result.get("draft")):
            if result.get("start_intake"):
                st.session_state.pop("chat_ticket_draft", None)
                st.session_state["chat_waiting_for_issue"] = True
            else:
                st.session_state["chat_ticket_draft"] = result["draft"]
            st.session_state["chat_intake_open"] = True
            st.session_state.pop("chat_intake_prompted", None)
            st.session_state["chat_draft_revision"] = st.session_state.get("chat_draft_revision",0) + 1
            threads[key] = (thread + [("user", None, message)])[-30:]
            if key is None:
                save_employee_chat(api)
            st.rerun()
        st.session_state.pop("chat_inventory_pdf", None)
        context = result.get("ticket_context")
        if context in lookup and context != ticket_id:
            key = context
            thread = threads.setdefault(key, [])
            history = opted.get(key, [])
            st.session_state["chat_switch_to"] = context
        updated_history = history + [message]
        opted[key] = updated_history[-4:]
        if context and context.casefold() not in result["reply"].casefold():
            result["reply"] = f'Work order {context}: ' + result["reply"]
        local_labels = {
            "recommendation_missing_next_step": "Saved records | Gemini did not give a practical next step",
            "unverified_approval_claim": "Saved records | Gemini mixed up a contract clause and an approval rule",
            "local_only": "Saved records · Gemini is off",
            "role_restricted": "Access policy",
            "model_rate_limit": "Saved records · Google temporarily limited requests",
            "disabled": "Saved records · Gemini is not configured",
            "private_input": "Saved records · possible private input was not sent",
            "model_timeout": "Saved records · Gemini took too long",
            "model_unavailable": "Saved records · Gemini was unavailable",
            "no_model_text": "Saved records · Gemini returned no answer",
        }
        source = ("Live Gemini" if result.get("source") == "gemini"
                  else local_labels.get(result.get("model_status"), "Saved records"))
        threads[key] = (thread + [("user", None, message), ("assistant", result.get("agent", "Specialist"),
                                                   result["reply"] + "\n\n" + source, result.get("evidence", []),
                                                   result.get("workspace_view"), result.get("contracts", []),
                                                   result.get("priorities"), result.get("ticket_choices", []),
                                                   result.get("payment_contracts", []),
                                                   result.get("analytics_context"),
                                                   result.get("analytics_evidence"))])[-30:]
        if (result.get("workspace_view") in (PANEL_RESULT_VIEWS | MANAGER_CHAT_VIEWS.keys() | {"contract_inventory"})
                or context in lookup):
            st.session_state["desk_result_revision"] = st.session_state.get("desk_result_revision", 0) + 1
        if role == "employee" and key is None:
            save_employee_chat(api)
        st.rerun()


def contract_page(api):
    data = api.contracts()
    if not data:
        st.info("No planned maintenance contracts are loaded.")
        return
    lookup = {item["document_id"]: item for item in data}
    for item in data:
        st.write(f"{item['title']} ({item['document_id']})")
        st.caption(f"{item['site']} · Revision {item['revision']} · {item['effective_date']} to {item['expires_on']}")
        st.text(item["schedule"])
    ident = st.selectbox("Contract document", tuple(lookup))
    if st.button("Load PDF"):
        st.session_state["contract_pdf"] = (ident, api.contract_pdf(ident))
    pdf = st.session_state.get("contract_pdf")
    if pdf and pdf[0] == ident:
        st.download_button("Download verified PDF", pdf[1], file_name=ident + ".pdf", mime="application/pdf")


def money(cents):
    return f"${cents // 100:,}.{cents % 100:02d}" if type(cents) is int and cents >= 0 else "Not recorded"


def ledger_page(api):
    data = api.invoice_ledger()
    st.metric("Paid (simulated)", money(data["paid_total_cents"]))
    if not data["invoices"]:
        st.info("No invoices are in the ledger.")
    for invoice in data["invoices"]:
        st.write(f"{invoice['id']} · {invoice['work_order']}")
        st.text(f"{invoice['status']} | Invoiced: {money(invoice['cents'])} | Approved quote: {money(invoice['approved_cents'])}")
    if data.get("history"):
        with st.expander("Invoice history"):
            for record in data["history"]:
                st.text(f"{record['invoice']} · {record['status']} · {record['at_utc']}")
    st.caption("Manager decisions are made on the Approvals page.")


def inspection_page(api):
    today = st.date_input("Fictional inspection date", date(2027, 1, 15), min_value=date(2027, 1, 1),
                          max_value=date(2027, 12, 31)).isoformat()
    for schedule in api.inspection_schedules(today):
        st.write(schedule["service"])
        st.text(f"{schedule['site']} · {schedule['frequency']} · Next due: {schedule['next_due'] or 'None'}")
    for job in api.inspections():
        st.text(f"{job['id']} · {job['state']} · Due: {job['due'] or 'Not yet set'}")
    st.caption("Run a schedule or confirm an inspection outcome on the Approvals page.")


def simulated_notice_sidebar(client, role):
    with st.sidebar.expander("Simulated ticket notifications"):
        st.caption("Fictional mail only. No email is sent.")
        try:
            rows = client.ticket_notices()
        except APIError as exc:
            if exc.status == 401:
                raise
            st.warning("Notifications are temporarily unavailable.")
            return
        if not rows:
            st.caption("No notifications yet.")
        for row in rows[:12]:
            event, ticket = row["event"], row["ticket"]
            label = {"urgent": "Urgent alert", "escalated": "Backup escalation"}.get(event, "Ticket status")
            st.text(f"{label} | {ticket}")
            st.caption(row["status"].replace("_", " ").title() +
                       (" · held: no verified address" if row["state"] == "held_unverified" else " · simulated"))
            if role == "manager" and event in {"urgent", "escalated"}:
                if row["acknowledged_by"]:
                    st.caption("Acknowledged")
                elif row["can_acknowledge"] and st.button("Acknowledge urgent alert", key=f"sim-ack-{ticket}-{event}"):
                    try:
                        client.acknowledge_ticket_alert(ticket)
                    except APIError as exc:
                        st.warning(str(exc))
                    else:
                        st.rerun()


def main():
    client = st.session_state.get("api")
    if client is None:
        try:
            login()
        except APIError as exc:
            st.error(str(exc))
        return
    try:
        identity = client.identity()
        role, username = identity["role"], identity.get("username")
        if role not in {"employee", "manager", "admin", "hr"}:
            clear_session(client)
            st.error("The backend did not return a supported role.")
            return
        role_label = {"manager":"Manager","employee":"Employee","admin":"Access Administrator","hr":"HR Reviewer (fictional)"}[role]
        if role == "manager" and username == "manager-2":
            role_label = "Assistant Manager"
        if role == "employee":
            role_label = {"employee-a":"Employee A","employee-b":"Employee B","employee-c":"Employee C"}.get(
                username, role_label)
        if identity.get("finance_review"):
            role_label="Finance Reviewer"
        with st.container(key="app_hero"):
            st.html('<div class="facilities-brand"><div class="facilities-brand-title">'
                    '<h1>Facilities Assistant</h1><p>Fictional records only</p></div>'
                    f'<span class="facilities-role">{role_label}</span></div>')
        if st.sidebar.button("Sign out"):
            try:
                client.sign_out()
            finally:
                clear_session(client)
            st.rerun()
        if role=="hr":
            from staff_access import access_request_page
            access_request_page(client,role)
            return
        if role == "admin":
            st.header("User access")
            access = client.user_access()
            if access.get("workflow_enabled"):
                from staff_access import access_request_page
                access_request_page(client,role)
            with st.expander("Create staff invitation",expanded=False):
                st.caption("Pick the access level. The recipient chooses their own password.")
                with st.form("staff_invite", clear_on_submit=True):
                    invite_username = st.text_input("New staff username", max_chars=50)
                    invite_role = st.selectbox("Access level", ("employee", "manager"), format_func=str.title)
                    invite_reason = st.text_input("Reason for granting access", max_chars=250)
                    invite = st.form_submit_button("Create one-time setup code",disabled=access.get("workflow_enabled",False))
                if invite:
                    try:
                        result = client.invite_staff(invite_username.strip().lower(), invite_role, invite_reason.strip())
                    except APIError as exc:
                        st.error(str(exc))
                    else:
                        st.success(f"Setup code for {result['username']}. It expires in one hour.")
                        st.caption("Share privately with this staff member. No message is sent automatically.")
                        st.code(result["setup_code"], language=None)
            st.table([{"Username": row["username"],
                       "Role": "Assistant Manager" if row["username"] == "manager-2" and row["role"] == "manager"
                               else row["role"].title(),
                       "Status": "Active" if row["active"] else "Inactive"}
                      for row in access["users"]])
            if access_notice := st.session_state.pop("access_notice", None):
                st.success(access_notice)
            manageable = {row["username"]: row for row in access["users"]
                          if row["username"] in access["access_revisions"]}
            if manageable and not access.get("workflow_enabled"):
                user_name = st.selectbox("Account to manage", list(manageable), index=None)
                if user_name:
                    enable = not manageable[user_name]["active"]
                    action = "Restore access" if enable else "Revoke access"
                    with st.form("user_access_change", clear_on_submit=True):
                        reason = st.text_input("Reason for the access change", max_chars=250)
                        confirmed = st.form_submit_button(action, type="primary")
                    if confirmed:
                        if not reason.strip():
                            st.warning("Enter a reason before changing access.")
                        else:
                            client.change_user_access(user_name, enable, access["access_revisions"][user_name], reason.strip())
                            st.session_state["access_notice"] = f"{user_name}: access {'restored' if enable else 'revoked'}."
                            st.rerun()
            from staff_access import audit_and_recovery
            # Compatibility with older demo frontend fixtures is limited to the old account screen.
            if "workflow_enabled" in access:
                audit_and_recovery(client,access)
            st.subheader("Vendor companies")
            st.table([{"Company": row["company_name"], "Vendor ID": row["vendor_id"],
                       "Related contracts": ", ".join(row["contract_ids"]) or "Not linked"}
                      for row in access["vendor_companies"]])
            if st.button("Manage verified offline vendor contacts"):
                st.session_state["vi_admin_open"]=not st.session_state.get("vi_admin_open",False)
            if st.session_state.get("vi_admin_open"):
                from offline_vendor_review import admin_contacts
                admin_contacts(client,access["vendor_companies"])
            if access["vendor_logins"]:
                st.subheader("Vendor login access")
                st.table(access["vendor_logins"])
            return
        if identity.get("finance_review"):
            from offline_invoice_review import finance_review_page
            finance_review_page(client)
            return
        if identity.get("simulated_ticket_notices"):
            simulated_notice_sidebar(client, role)
        if notice := st.session_state.pop("notice", None):
            st.success(notice)
        if role=="manager":
            if identity.get("staff_workflow_enabled") and st.sidebar.button("Staff access requests"):
                st.session_state["staff_requests_open"]=True
            if identity.get("staff_workflow_enabled") and st.session_state.get("staff_requests_open"):
                if st.button("Back to facilities chat"):
                    st.session_state.pop("staff_requests_open",None)
                    st.rerun()
                from staff_access import access_request_page
                access_request_page(client,role)
                return
            if identity.get("audit_checkpoint"):
                if st.sidebar.button("Audit evidence and corrections"):
                    st.session_state["audit_open"]=True
                    st.session_state.pop("ticket_relationships_open",None)
                    st.session_state.pop("vi_review_open",None)
                if st.session_state.get("audit_open"):
                    if st.button("Back from audit evidence"):
                        st.session_state.pop("audit_open",None)
                        st.session_state.pop("audit_export",None)
                        st.rerun()
                    from audit_checkpoint_review import audit_page
                    audit_page(client)
                    return
            if identity.get("ticket_relationships"):
                if st.sidebar.button("Review related reports"):
                    st.session_state["ticket_relationships_open"]=True
                if st.session_state.get("ticket_relationships_open"):
                    if st.button("Back from related reports"):
                        st.session_state.pop("ticket_relationships_open",None)
                        st.rerun()
                    from ticket_relationship_review import relationship_page
                    relationship_page(client)
                    return
            if st.sidebar.button("Offline vendor review and outbox"):
                st.session_state["vi_review_open"]=True
            if st.session_state.get("vi_review_open"):
                if st.button("Back to facilities chat"):
                    st.session_state.pop("vi_review_open",None)
                    st.session_state.pop("vi_pdf",None)
                    st.rerun()
                from offline_vendor_review import reviewer_queue
                reviewer_queue(client)
                return
        st.session_state.pop("next_page", None)
        chat_page(client, role)
    except APIError as exc:
        if exc.status == 401:
            clear_session(client)
            st.rerun()
        st.error(str(exc))


def service_report_page(client, role):
    tickets = [row for row in client.tickets() if not row["id"].startswith("WO-PORTAL-DEMO-SPEND-")]
    ticket = choose_ticket(tickets,"report-ticket")
    if not ticket:
        return
    ident = ticket["id"]
    report = client.service_report(ident)
    if report:
        st.text(report["report_id"] + " | " + report["visit_ref"])
        st.text("Approved scope: " + report["scope"])
        st.text("Completion date: " + report["completed_on"])
        st.text(report["summary"])
        if report["verified_at"]:
            st.success("Verified service report.")
        elif role == "manager" and st.button("Verify this exact service report"):
            client.verify_service_report(ident,report["report_id"])
            success("Service report verified. No invoice was approved or paid.")
        else:
            st.info("Waiting for separate manager verification.")
    elif role == "employee" and ticket.get("status") in {"approved_diagnosis_pending","approved_followup_pending","in_progress"}:
        with st.form("saved-service-report-"+ident):
            visit = st.text_input("Visit reference",max_chars=60)
            completed = st.date_input("Completed on",date.today(),max_value=date.today())
            summary = st.text_area("What work was completed?",max_chars=800)
            submit = st.form_submit_button("Save service report for manager review")
        if submit:
            client.submit_service_report(ident,completed.isoformat(),visit,summary)
            success("Service report saved. It is not verified yet.")
    else:
        st.info("No service report is saved. The work scope must be approved before the ticket owner can submit it.")


def queue(client):
    if st.button("Refresh tickets"):
        st.rerun()
    selected = choose_ticket(client.tickets(), "queue-ticket")
    if selected:
        ticket_panel(client.ticket(selected["id"]))


main()
