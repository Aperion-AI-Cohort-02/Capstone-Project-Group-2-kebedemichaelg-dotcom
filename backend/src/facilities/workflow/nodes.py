from os import getenv
import re

from .state import FacilityState
from tools import demo_invoice_evidence, demo_maintenance_contract, demo_service_terms, focused_contract_clause, match_invoice, read_ticket, search_contract


def model_demo_enabled(state):
    # Model access is case-independent; only verified or normalized facts are passed.
    return getenv("FACILITIES_GEMINI_DEMO") == "1"


def _with_model(state, specialist, explain, *facts):
    """Save advisory text separately from tool facts and workflow controls."""
    explanation_key = specialist + "_explanation"
    status_key = specialist + "_model_status"
    result = {explanation_key: "", status_key: "not_enabled"}
    if not model_demo_enabled(state):
        return result
    if explain is None:
        result[status_key] = "no_evidence"
        return result
    try:
        explanation = explain(*facts)
    except Exception as exc:
        result[status_key] = (
            "blocked_quota" if str(getattr(exc, "code", None)) == "429" else "unavailable"
        )
        return result
    if explanation:
        result[explanation_key] = explanation
        result[status_key] = "gemini"
    else:
        result[status_key] = "unavailable"
    return result


def doc_lens(state: FacilityState) -> dict:
    """Find contract evidence and optionally explain it with Gemini."""
    from gemini_contract import explain_contract

    request = state["employee_request"]
    portal_maintenance = (getenv("FACILITIES_ROLE_DEMO") == "1"
                          and state.get("portal_owner") and state.get("ticket_category") == "maintenance")
    portal_key = (state.get("facility_building"), state.get("facility_asset_id"), state.get("facility_category"))
    portal_assets = {
        ("a", "ahu-204", "hvac"): "Building A Room 204 air handler",
        ("a", "ahu-204", "inspections"): "Building A Room 204 air handler",
        ("a", "el-01", "elevator"): "Building A elevator EL-01",
        ("a", "el-01", "inspections"): "Building A elevator EL-01",
        ("a", "lobby", "pest"): "Building A pest control PEST-A",
    }
    canonical = portal_assets.get(portal_key) if portal_maintenance else None
    # The selected building and asset identify the contract, not an ID typed in
    # the description. The description only supplies the work classification.
    scope = []
    if re.search(r"\b(?:routine|scheduled|planned|preventive|monthly|quarterly|annual)\b", request, re.I):
        scope.append("scheduled maintenance")
    if re.search(r"\b(?:too hot|too cold|fault|troubleshoot\w*|diagnos\w*|not working|not starting|not running|broken|repair\w*|extra visit)\b", request,re.I):
        scope.append("diagnostic troubleshooting")
    if re.search(r"\b(?:modernization|third-party inspection|fuel delivery|capital replacement|wildlife removal|structural exclusion)\b",request,re.I):
        scope.append("capital replacement")
    asset_request = " ".join([canonical, *scope]) if canonical else request
    if portal_maintenance:
        result = {"answer":"No current contract is verified for the selected asset. Confirm coverage before requesting vendor work.",
                  "citation":"None"}
        if canonical and canonical.startswith("Building A Room 204"):
            result = demo_maintenance_contract(asset_request) or result
    else:
        result = search_contract(request)
    if (not portal_maintenance and result["citation"] == "None" and state.get("ticket_category") == "maintenance"
            and model_demo_enabled(state)
            and not re.search(r"\b(contract|agreement|clause|warranty|coverage)\b", request, re.I)):
        result = demo_maintenance_contract(request) or result
    terms = {}
    if canonical or (not portal_maintenance and model_demo_enabled(state)):
        try:
            terms = demo_service_terms(asset_request)
        except (OSError, ValueError, KeyError, IndexError):
            terms = {}
    if canonical and canonical.endswith("EL-01") and terms:
        target = "PM-01" if terms["contract_coverage"].startswith("Scheduled") else "F-02"
        result = focused_contract_clause(target,terms) or result
    focused = focused_contract_clause(request, terms) if state.get("ticket_category") == "contract" else None
    if focused:
        result = focused
    elif terms and (result["citation"] == "None" or re.search(r"\b(term|expires?|schedule|coverage|scope|rate|markup|fee|charge)\b", request, re.I)):
        result = {"answer": terms["contract_terms"] + " " + terms["contract_pricing"],
                  "citation": terms["contract_terms_source"]}
    citation = result["citation"]
    return {
        **terms,
        "contract_answer": result["answer"],
        "contract_citation": citation,
        **_with_model(state, "contract", explain_contract if citation and citation != "None" else None,
                      result["answer"], citation),
    }


def diagnostic_scheduling_draft(work_order_id: str) -> str:
    """Unsent availability request, never an authorization."""
    return ("Please send your earliest availability for a diagnostic visit for work order "
            + work_order_id + ". Confirm the applicable hourly rate, minimum and any callout fees. "
            "Please wait for written authorization before confirming the visit. After diagnosis, send written "
            "findings and a separate itemized repair quote, including labor hours, parts and any markup. "
            "Do not begin repairs without separate written approval.")


def maint_watch(state: FacilityState) -> dict:
    """Read the reference ticket and recommend a next step; never dispatch."""
    ticket = read_ticket(state["work_order_id"])
    # Only a fixed category and normalized lookup result go to Gemini, never
    # the employee description, location, work-order number, or email contents.
    category = state.get("facility_category")
    if category not in {"hvac", "plumbing", "electrical", "building", "inspections", "elevator", "generator", "pest"}:
        category = "general maintenance"
        request = state.get("employee_request", "")
        if re.search(r"\b(hvac|air handler|filter|too hot|too cold)\b", request, re.I):
            category = "hvac"
        elif re.search(r"\b(plumbing|water leak|pipe)\b", request, re.I):
            category = "plumbing"
        elif re.search(r"\b(inspection|sprinkler|elevator)\b", request, re.I):
            category = "inspections"
    coverage = state.get("contract_coverage", "")
    citation = state.get("contract_citation")
    draft = ""
    if citation and citation != "None" and coverage.startswith("Billable"):
        recommendation = ("Approve a diagnostic visit only. The contract labor minimum is not a spending cap. "
                          "Require written findings and a separate itemized repair quote before any repair starts.")
        draft = diagnostic_scheduling_draft(state["work_order_id"])
    elif citation and citation != "None" and coverage.startswith("Scheduled"):
        recommendation = "Confirm this request is the scheduled service covered by the cited agreement."
        draft = ("Please confirm availability for the included scheduled service on work order "
                 + state["work_order_id"] + ". This is a draft; no visit is booked.")
    else:
        recommendation = "Confirm the asset, contract coverage, and work scope first. No vendor draft was created."
    return {
        "ticket_status": ticket["ticket_status"],
        "maintenance_recommendation": recommendation,
        "is_maintenance": True,
        "vendor_draft": draft,
        "manager_approved": False,
        **_maintenance_model(state, category),
    }


def _maintenance_model(state, category, stage="Manager approval not yet recorded."):
    from gemini_contract import explain_maintenance
    request = state.get("employee_request", "")
    # Whitelisted classifications, not copied phrases from untrusted text.
    signals = (
        ("reported malfunction", r"\b(?:not working|not starting|broken|fault|too hot|too cold|leak\w*)\b"),
        ("routine or scheduled service", r"\b(?:routine|scheduled|preventive|monthly|annual|quarterly)\b"),
        ("diagnostic or repair request", r"\b(?:diagnos\w*|troubleshoot\w*|repair\w*)\b"),
    )
    reported = ", ".join(label for label, pattern in signals if re.search(pattern, request, re.I))
    if reported:
        category = f"{category}; {reported}"
    citation = state.get("contract_citation")
    return _with_model(
        state, "maintenance", explain_maintenance,
        category, "verified contract found" if citation not in {None, "", "None"} else "no verified contract",
        state.get("contract_coverage", "unverified; ask for human review"),
        state.get("contract_labor_estimate", ""), citation or "",
        stage, state.get("contract_answer", "") if citation not in {None, "", "None"} else "",
    )


def maintenance_followup(state: FacilityState) -> dict:
    """Refresh advisory text only, after an authorized review; no side effects."""
    category = state.get("facility_category", "maintenance")
    if category not in {"hvac", "elevator", "generator", "plumbing", "electrical", "pest", "building", "inspections"}:
        category = "maintenance"
    stage = ("Manager approved diagnosis only. No visit has been booked; repair is not authorized."
             if str(state.get("contract_coverage", "")).startswith("Billable") else
             "Manager review is approved. Do not assume any booking or work completion.")
    return _maintenance_model(state, category, stage)


def spend_guard(state: FacilityState) -> dict:
    """Compare the invoice with the approved amount only when both are known."""
    approved = state.get("approved_amount")
    invoice = state.get("invoice_amount")
    evidence = {}
    if state.get("ticket_category") == "invoice":
        try:
            evidence = demo_invoice_evidence(state.get("employee_request", "")) or {}
        except (OSError, ValueError, KeyError):
            return {"budget_status": "invoice_evidence_unavailable"}
        if evidence:
            approved = evidence["approved_amount"]
            invoice = evidence["invoice_amount"]

    if approved is None or invoice is None:
        return {"budget_status": "awaiting_amounts"}

    result = match_invoice(approved, invoice)
    model = {}
    if evidence:
        from gemini_contract import explain_invoice

        model = _with_model(
            state, "invoice", explain_invoice, approved, invoice,
            result["difference"], result["budget_status"], evidence["invoice_source"],
        )
    return {
        **evidence,
        "budget_status": result["budget_status"],
        "invoice_variance": str(result["difference"]),
        **model,
    }
