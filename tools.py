from datetime import date
from decimal import Decimal
from pathlib import Path
import re

_DEMO_ROOT = Path(__file__).with_name('demo_data')

# Fictional data only, for the thin slice.
# Later these same three functions will read SQLite / your documents.
CONTRACTS = {
    "hvac maintenance": {
        "answer": "Scheduled HVAC maintenance is covered.",
        "citation": "HVAC Contract, Section 2.1",
    },
}

TICKETS = {
    "WO-101": {
        "employee_request": "AC is not cooling on the 2nd floor.",
        "ticket_status": "open",
    },
}


def _demo_pdf_page(name: str) -> str:
    from docs_repository import read_demo_pdf_page
    return read_demo_pdf_page(name, _DEMO_ROOT)


def _document_field(text: str, label: str) -> str:
    match = re.search(r"^" + re.escape(label) + r":[ \t]*(.+)$", text, re.M)
    if not match:
        raise ValueError(f"Missing PDF field: {label}")
    return match.group(1).strip()


def demo_invoice_evidence(request: str) -> dict | None:
    """Extract numbers and shared identifiers from two trusted fictional PDFs."""
    choices = {
        "DEMO-INV-204": "DEMO-QUOTE-204",
        "DEMO-INV-HVAC204": "DEMO-QUOTE-HVAC204",
        "DEMO-INV-HVAC204-CORRECTED": "DEMO-QUOTE-HVAC204",
        "DEMO-INV-PORTAL-HVAC204": "DEMO-QUOTE-PORTAL-HVAC204",
    }
    matches = [ident for ident in choices if re.search(r"(?<![A-Z0-9-])" + ident + r"(?![A-Z0-9-])", request, re.I)]
    if len(matches) != 1:
        return None
    ident = matches[0]
    invoice = _demo_pdf_page("invoice-" + ident + ".pdf")
    quote = _demo_pdf_page("quote-" + choices[ident] + ".pdf")
    if _document_field(invoice, "Invoice ID") != ident:
        raise ValueError("The invoice ID does not match its registered PDF.")
    work_order = _document_field(invoice, "Work order ID")
    supplied_ids = set(re.findall(r"\bWO-(?:GEMINI-DEMO-)?[A-Z0-9]+(?:-[A-Z0-9]+)*\b", request, re.I))
    if supplied_ids and {s.upper() for s in supplied_ids} != {work_order.upper()}:
        raise ValueError("The supplied work order does not match the invoice.")
    if ident in {"DEMO-INV-HVAC204", "DEMO-INV-HVAC204-CORRECTED", "DEMO-INV-PORTAL-HVAC204"} and (
        _document_field(invoice, "Contract ID") != _document_field(quote, "Contract ID")
        or _document_field(invoice, "Contract ID") != "DEMO-HVAC-2026"
    ):
        raise ValueError("The invoice and quote do not refer to the same contract.")
    quote_id = _document_field(quote, "Quote ID")
    if (
        _document_field(invoice, "Linked quote ID") != quote_id
        or any(_document_field(invoice, key) != _document_field(quote, key)
               for key in ("Work order ID", "Vendor ID", "Currency"))
    ):
        raise ValueError("Fictional invoice and quote do not refer to the same work.")
    return {
        "invoice_work_order_ref": work_order,
        "approved_amount": Decimal(_document_field(quote, "Approved total")),
        "invoice_amount": Decimal(_document_field(invoice, "Invoice total")),
        "invoice_source": _document_field(invoice, "Invoice ID") + " p. 1 / " + quote_id + " p. 1",
    }


def search_contract(question: str) -> dict:
    """DocLens: look up a contract rule, return the answer + its source."""
    key = question.lower()
    if re.search(r"\bDEMO-HVAC-2025\b|\bC-08\b", question, re.I):
        return {"answer": "That agreement is superseded. Verify the current agreement.", "citation": "None"}
    if re.search(r"\bDEMO-HVAC-2026\b|\bC-1[78]\b", question, re.I):
        sites = {s.casefold() for s in re.findall(r"\b(?:building|site)\s+([a-z0-9-]+)\b", question, re.I)}
        if sites.difference({"a"}):
            return {"answer": "The cited Building A HVAC agreement does not verify coverage for the stated site.",
                    "citation": "None"}
        clause = "C-18" if re.search(r"\bC-18\b", question, re.I) else "C-17"
        try:
            page = _demo_pdf_page("contract-DEMO-HVAC-2026.pdf")
            if _document_field(page, "Agreement status") == "active":
                return {
                    "answer": _document_field(page, "Clause " + clause),
                    "citation": _document_field(page, "Document ID") + " / clause " + clause + " / p. 1",
                }
        except (OSError, ValueError, KeyError, IndexError):
            return {"answer": "Could not verify the contract PDF. Ask a reviewer.", "citation": "None"}
    for name, result in CONTRACTS.items():
        if name in key:
            return result
    return {
        "answer": "No clear contract rule found — escalate to a human.",
        "citation": "None",
    }


# Fictional demonstration asset register. It links equipment to a document
# and clause; the wording of the rule always comes from the PDF itself.
_DEMO_ASSET_CONTRACT = {
    ("a", "204", "hvac"): ("DEMO-HVAC-2026", "C-17"),
}


def demo_maintenance_contract(request: str) -> dict | None:
    """Resolve the demo asset without asking the requester for a contract ID."""
    rooms = set(re.findall(r"\broom\s+([0-9]+[a-z]?)\b", request, re.I))
    # The designated fictional walkthrough is for Building A if no site is given.
    # An explicitly named different site or ambiguous room never gets this clause.
    buildings = set(re.findall(r"\b(?:building|site)\s+([a-z0-9-]+)\b", request, re.I))
    if len(rooms) != 1 or len(buildings) > 1:
        return None
    if not re.search(r"\b(hvac|air handler|filter|too hot|too cold|thermostat|air conditioning)\b", request, re.I):
        return None
    key = (next(iter(buildings), "a").casefold(), next(iter(rooms)).casefold(), "hvac")
    link = _DEMO_ASSET_CONTRACT.get(key)
    return search_contract(" ".join(link)) if link else None


# Explicit fictional Building A asset-to-contract links; never search arbitrary paths.
_DEMO_SERVICE_DOCS = {
    "hvac": "DEMO-HVAC-2026",
    "elevator": "DEMO-ELEV-2026",
    "generator": "DEMO-GEN-2026",
    "pest": "DEMO-PEST-2026",
}
_DEMO_ASSET_PATTERNS = {
    "hvac": r"\broom\s+204\b.*\b(hvac|air handler|filter|too hot|too cold|thermostat)\b",
    "elevator": r"\bEL-01\b",
    "generator": r"\bGEN-01\b",
    "pest": r"\bPEST-A\b",
}


def demo_service_terms(request: str, *, as_of: date | None = None) -> dict:
    """Return only document-backed details for a single identified fictional asset."""
    named = [key for key, doc in _DEMO_SERVICE_DOCS.items() if re.search(r"\b" + doc + r"\b", request, re.I)]
    inferred = [key for key, p in _DEMO_ASSET_PATTERNS.items() if re.search(p, request, re.I)]
    if named and inferred and set(named) != set(inferred):
        return {}
    matches = named or inferred
    sites = {s.casefold() for s in re.findall(r"\b(?:building|site)\s+([a-z0-9-]+)\b", request, re.I)}
    rooms = {s.casefold() for s in re.findall(r"\broom\s+([0-9]+[a-z]?)\b", request, re.I)}
    if (len(matches) != 1 or sites.difference({"a"}) or len(rooms) > 1
            or (matches[0] == "hvac" and rooms.difference({"204"}))
            or re.search(r"\bDEMO-HVAC-2025\b|\bC-08\b", request, re.I)):
        return {}
    domain = matches[0]
    doc = _DEMO_SERVICE_DOCS[domain]
    page = _demo_pdf_page("contract-" + doc + ".pdf")
    if _document_field(page, "Document ID") != doc or _document_field(page, "Agreement status") != "active":
        return {}
    start, end = (date.fromisoformat(_document_field(page, k)) for k in ("Effective from", "Expires"))
    if not start <= (as_of or date.today()) <= end:
        return {}
    clause_ids = ("T-01", "PM-01", "S-01", "S-02", "F-01", "F-02", "F-03", "F-04", "A-01")
    clauses = {k: _document_field(page, "Clause " + k) for k in clause_ids}
    rate = re.fullmatch(r"Business-hours diagnostics USD (\d+\.\d{2})/hour; (\d+)-hour minimum\.", clauses["F-02"])
    markup = re.search(r"plus (\d+)% markup", clauses["F-03"])
    if not rate or not markup:
        raise ValueError("Unrecognized demo service pricing")
    hourly, minimum = Decimal(rate[1]), int(rate[2])
    billable = re.search(r"\b(too hot|too cold|fault|troubleshoot\w*|diagnos\w*|not working|not starting|broken|repair\w*|extra visit)\b", request, re.I)
    planned = re.search(r"\b(routine|scheduled|planned|preventive|monthly|quarterly|annual)\b", request, re.I)
    exclusion = re.search(r"\b(modernization|third-party inspection|fuel delivery|capital replacement|wildlife removal|structural exclusion)\b", request, re.I)
    parts = re.search(r"\b(parts?|materials?|replace\w*)\b", request, re.I)
    if exclusion:
        status = "Review required: possible scope exclusion"
    elif planned and (billable or (parts and domain != "hvac")):
        status = "Review required: mixed work"
    elif billable:
        status = "Billable diagnostics; approval required"
    elif planned:
        status = "Scheduled service included, subject to scope and asset confirmation"
    else:
        status = "Review required: verify requested scope"
    return {
        "contract_terms": (
            f'{doc} | {_document_field(page, "Asset ID")} | {clauses["T-01"]} '
            f'{clauses["PM-01"]} {clauses["S-01"]} {clauses["S-02"]} {clauses["F-01"]} [p. 1]'
        ),
        "contract_coverage": status,
        "contract_pricing": f'{clauses["F-02"]} {clauses["F-03"]} {clauses["F-04"]} [{doc} / F-02 to F-04 / p. 1]',
        "contract_labor_estimate": format(hourly * minimum, ".2f") if billable and not planned and not exclusion else "",
        "contract_material_markup": markup[1] + "%",
        "contract_terms_source": f"{doc} / T-01, PM-01, S-01, S-02, F-01 to F-04 / p. 1",
        "contract_service_id": doc,
    }



def focused_contract_clause(request: str, terms: dict) -> dict | None:
    """Return only the requested PDF clauses, with exact page citations."""
    doc = terms.get("contract_service_id")
    if doc not in _DEMO_SERVICE_DOCS.values():
        return None
    topics = (
        ("F-03", r"\b(?:mark[\s-]?up|uplift|margin|supplier cost|vendor cost)\b|"
                 r"\b(?:percent(?:age)?|surcharge|premium|add\w*)\b.{0,45}\b(?:parts?|materials?|components?)\b|"
                 r"\b(?:parts?|materials?|components?)\b.{0,45}\b(?:percent(?:age)?|surcharge|premium|add\w*)\b"),
        ("F-04", r"\b(?:overtime|after hours|after-hours|above the minimum|"
                 r"beyond the minimum|exceed\w* the minimum|quote required|required quote)\b"),
        ("F-02", r"\b(?:hourly|per hour|labor rate|minimum hours?|hour minimum|callout rate)\b"),
        ("F-01", r"\b(?:annual (?:fixed )?(?:fee|price|cost)|fixed maintenance fee)\b"),
        ("PM-01", r"\b(?:maintenance schedule|visits per year|routine schedule|how often|visit frequency)\b"),
        ("T-01", r"\b(?:contract term|agreement term|term ends?|expires?|expiration|renewal)\b"),
        ("S-01", r"\b(?:included services|what is included|included scope)\b"),
        ("S-02", r"\b(?:exclusions?|excluded|outside scope)\b"),
    )
    allowed = {name for name, _ in topics} | {"F-04","A-01"}
    if doc == "DEMO-HVAC-2026":
        allowed |= {"C-17","C-18"}
    explicit = {clause for clause in allowed if re.search(r"\b"+clause+r"\b",request,re.I)}
    selected = sorted(explicit or {clause for clause, pattern in topics if re.search(pattern,request,re.I)})
    if not selected:
        return None
    try:
        page = _demo_pdf_page("contract-" + doc + ".pdf")
        return {
            "answer": " ".join(_document_field(page, "Clause " + clause) for clause in selected),
            "citation": "; ".join(f"{doc} / clause {clause} / p. 1" for clause in selected),
        }
    except (OSError, ValueError, KeyError, IndexError):
        return None



def read_ticket(work_order_id: str) -> dict:
    """MaintWatch: read one ticket by its work-order ID."""
    return TICKETS.get(work_order_id, {"employee_request": "", "ticket_status": "not found"})


def match_invoice(approved_amount: Decimal, invoice_amount: Decimal) -> dict:
    """SpendGuard: compare invoice to approved amount. Decimal, never float."""
    difference = invoice_amount - approved_amount
    return {
        "difference": difference,
        "budget_status": "matches" if difference == Decimal("0") else "mismatch",
    }
