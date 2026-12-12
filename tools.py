from decimal import Decimal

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


def search_contract(question: str) -> dict:
    """DocLens: look up a contract rule, return the answer + its source."""
    key = question.lower()
    for name, result in CONTRACTS.items():
        if name in key:
            return result
    return {
        "answer": "No clear contract rule found — escalate to a human.",
        "citation": "None",
    }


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
