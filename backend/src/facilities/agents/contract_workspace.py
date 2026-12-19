"""Read-only manager contract view grounded in verified agreements, not guessed vendor links."""
import re
from datetime import date
from .advisor_chat import AGREEMENT_TYPES, SCENARIO, SENSITIVE, TICKET_REFERENCE
from .worklist import tidy
from .evidence_resolution import LookupOutcome

from ..db.vendor_directory import VENDOR_DIRECTORY

_VENDOR = re.compile(r"\b(?:contractor|vendor|who (?:services|maintains))\b", re.I)
_AGREEMENT = re.compile(r"\b(?:contract|agreement)s?\b", re.I)
_SITE = re.compile(r"\bbuilding\s+([a-z]|\d{1,6})\b", re.I)
_FOLLOW = re.compile(r"\b(?:nationwide|local|history|proposals?|quotes?|invoices?|show|open|cover)\b",re.I)
_LOOKUP = re.compile(r"\b(?:do we have|is there|who|which vendor|show|open|view|what (?:contract|agreement))\b",re.I)


def request_scope(message, history, refs):
    if refs or TICKET_REFERENCE.search(message) or SCENARIO.match(message) or SENSITIVE.search(message):
        return None
    matches = [kind for kind, pattern in AGREEMENT_TYPES.items() if re.search(pattern,message,re.I)]
    site = _SITE.search(message)
    if matches and (_VENDOR.search(message) or (_AGREEMENT.search(message) and _LOOKUP.search(message))):
        return matches, site.group(1).upper() if site else None
    if not matches and _FOLLOW.search(message):
        for prior in reversed(history[-3:]):
            scope = request_scope(prior, (), ())
            if scope:
                return scope[0], site.group(1).upper() if site else scope[1]
    return None


def answer_contract(scope, rows, review_for=None, *, today=None):
    from planned_contracts import list_planned_contracts, read_planned_contract_pdf
    categories, building = scope
    now = (today or date.today()).isoformat()
    name = "Contract Specialist"
    contracts, parts, evidence, links = [], [], [], []
    outcomes = []
    for kind in categories:
        matches = [r for r in list_planned_contracts() if r["category"] == kind and
                   r["effective_date"] <= now <= r["expires_on"] and
                   (not building or r["site"].casefold() == ("Building " + building).casefold())]
        if len(matches) > 1:
            outcomes.append(LookupOutcome.CLARIFY)
            parts.append("More than one agreement matches. Which site or asset: " +
                         ", ".join(sorted({r["site"] + " / " + r["asset_id"] for r in matches})) + "?")
            continue
        if not matches:
            outcomes.append(LookupOutcome.MISSING)
            parts.append("I couldn't verify a current " + kind + " agreement" +
                         (" for Building " + building if building else "") + " in the saved records.")
            continue
        row = matches[0]; ident = row["document_id"]
        try:
            verified = read_planned_contract_pdf(ident)
        except (OSError, ValueError):
            verified = None
        if not verified:
            outcomes.append(LookupOutcome.MISSING)
            parts.append("I found " + ident + " in the index, but couldn't verify the original PDF.")
            continue
        asset, site, vendor = row["asset_id"], row["site"], row["vendor_id"]
        vendor_name = VENDOR_DIRECTORY.get(vendor)
        company = f"{vendor_name} (fictional vendor, ID {vendor})" if vendor_name else f"vendor ID {vendor}"
        parts.append(f"Yes. {company} is listed for {site}, asset {asset}, in the {row['title']} "
                     f"({ident}, page 1). It runs from {row['effective_date']} through {row['expires_on']}. "
                     "The saved agreement is site-specific; it does not establish nationwide coverage.")
        related, documents = [], []
        for ticket in rows:
            if ticket.get("category") != kind or ticket.get("location","").split(" / ")[0].casefold() != site.casefold():
                continue
            related.append({"id":ticket["id"],"status":ticket["status"],"title":tidy(ticket.get("description"))})
            if review_for:
                try:
                    possible = (review_for(ticket["id"]) or {}).get("spend_documents", [])
                    for doc in possible:
                        if doc.get("vendor")==vendor and doc.get("kind") in {"quote","invoice","proposal"}:
                            documents.append({"kind":doc["kind"],"id":doc["id"],"work_order":ticket["id"]})
                except (OSError, ValueError):
                    continue
        record = {key:row[key] for key in ("document_id","title","vendor_id","site","asset_id",
                                              "effective_date","expires_on","schedule","revision")}
        record.update(vendor_name=vendor_name, related_work=related[:8], matched_documents=documents[:8])
        contracts.append(record)
        evidence.append({"specialist":name,"label":ident + " · page 1","value":site + " / " + asset + " · " + vendor})
        links.append({"label":"Open original agreement","path":"/portal/contract-source/"+ident+"#page=1"})
        if documents:
            parts.append("The panel lists related documents with the same saved vendor ID.")
        elif related:
            parts.append("The panel shows work at the same site and service category, separately. "
                         "No quote, proposal, or invoice was verified as belonging to this contractor.")
    outcome = (LookupOutcome.CLARIFY if LookupOutcome.CLARIFY in outcomes else
               LookupOutcome.MISSING if outcomes or not contracts else LookupOutcome.MATCH)
    return {"agent":name,"source":"records","model_status":None,"reply":" ".join(parts),"lookup_outcome":outcome,
            "evidence":evidence,"links":links,"workspace_view":"contract" if contracts else None,"contracts":contracts}


def contract_inventory(rows):
    """List the authorized library; the PDF endpoint independently checks access."""
    documents = [{"title":tidy(row["title"],220), "document_id":row["document_id"],
                  "vendor_name":VENDOR_DIRECTORY.get(row["vendor_id"]) or "Vendor name not on file"}
                 for row in rows if row.get("title")]
    documents = [row for row in documents if row["title"]]
    if not documents:
        text = "I couldn't find any listed contracts. I can't infer whether other agreements exist."
    else:
        noun = "contract" if len(documents) == 1 else "contracts"
        text = (f"I found {len(documents)} {noun} in the Facilities library."
                + "\n\n" + "\n".join("- " + row["title"] + " | " + row["vendor_name"] for row in documents)
                + "\n\nYou can open any original PDF or ask me about a contract.")
    return {"agent":"Contract Specialist", "reply":text, "source":"records",
            "workspace_view":"contract_inventory" if documents else None,
            "contracts":documents,
            "lookup_outcome":LookupOutcome.MATCH if documents else LookupOutcome.MISSING}
