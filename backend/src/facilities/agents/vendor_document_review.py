"""Read-only evidence review for pinned fictional quote and contract PDFs."""
from io import BytesIO
import json
import os

from pypdf import PdfReader

from ..db.demo_vendor_proposals import DOCUMENT_KINDS, document, queue

CHECKS = {
    "quote": {
        "scope": "Compare the quoted scope with the documented request.",
        "price": "Check the proposed price against the manager-approved budget.",
    },
    "proposal": {
        "scope": "Compare the proposed scope and deliverables with the request.",
        "terms": "Confirm price, exclusions, and dates before accepting the proposal.",
    },
    "invoice": {
        "approved_quote": "Find the approved quote and compare amounts and scope.",
        "completion": "Find the verified service report before allowing payment.",
        "prior_payment": "Check for an existing invoice or payment on this work order.",
    },
    "contract_draft": {
        "dates": "Confirm the effective date and expiration date.",
        "obligations": "Review the scope, service obligations, and price.",
        "approval": "Have the manager review the exact draft before asking for signatures.",
    },
    "contract_claimed_signed": {
        "signatures": "Verify the required signatures independently.",
        "revision": "Verify that the signed copy matches the exact approved revision.",
    },
}


def analyze(ident, *, use_gemini=False):
    # The fixture store only returns byte-for-byte pinned PDFs. This is not a parser for live email attachments.
    pdf = document(ident)
    if pdf is None:
        return None
    record = next((item for item in queue() if item["id"] == ident), None)
    if record is None or record["intake_kind"] not in CHECKS:
        return None
    kind = record["intake_kind"]
    pages = []
    for number, page in enumerate(PdfReader(BytesIO(pdf)).pages, 1):
        for line in (page.extract_text() or "").splitlines():
            text = line.strip()
            if text.startswith(("Work order:", "Scope:", "Proposed price:", "Proposed or billed amount:", "Term:")):
                pages.append({"page": number, "text": text})
    options = CHECKS[kind]
    order, source = list(options), "records"
    if use_gemini and os.getenv("FACILITIES_ADVISOR_CHAT_GEMINI") == "1" and pages:
        from .gemini_contract import _explain
        try:
            suggested = json.loads(_explain(json.dumps({
                "fictional_document_type": kind, "fictional_pdf_evidence": pages, "checks": options,
            }), system_instruction=(
                "Rank the provided review checks for this fictional evidence. Return only a JSON array "
                "with each provided check ID exactly once. Do not add facts, instructions, or decisions."
            )))
            if (isinstance(suggested, list) and len(suggested) == len(options)
                    and all(isinstance(item, str) for item in suggested) and set(suggested) == set(options)):
                order, source = suggested, "gemini_prioritized"
        except Exception:
            pass  # Preserve the full local checklist.
    return {"source": source, "evidence": pages, "checks": [options[k] for k in order],
            "status": "human_review_required",
            "specialist": DOCUMENT_KINDS[kind][1], "external_actions": False}
