"""Read-only, clearly labeled forecast scenarios for the isolated fictional invoice ledger.
No inference from budget snapshots, unknown months, unpaid invoices or model text.
"""
from collections import defaultdict
from datetime import date, datetime, timezone
import json, sqlite3
from fastapi import HTTPException
from .spending import _ALIASES, _LABELS, report_category
from ..db.offline_invoice_ledger import _fields
from ..db import invoice_audit_chain as audit

HORIZONS={1,3,12}
WINDOW=6
BASIS="isolated_fictional_invoice_postings"

def shift_month(day,delta):
    year,month=divmod(day.year*12+day.month-1+delta,12)
    return date(year,month+1,1)

def estimate_from_records(records,*,today,months,commitments,categories="all"):
    """Median of six observed complete monthly net totals; never a predicted trend."""
    if type(months) is not int or months not in HORIZONS:
        raise HTTPException(422,"Choose one, three or twelve full months.")
    start=shift_month(today,-WINDOW)
    current=today.replace(day=1)
    keys=[shift_month(start,i).strftime("%Y-%m") for i in range(WINDOW)]
    totals=defaultdict(int);positive=defaultdict(set)
    for row in records:
        d=row["date"]
        if start<=d<current:
            k=d.strftime("%Y-%m")
            totals[k]+=row["cents"]
            if row["cents"]>0:positive[k].add(row["ticket_id"])
    observed=[{"month":k,"net_cents":totals[k] if positive[k] else None,
               "positive_work_orders":len(positive[k])} for k in keys]
    distinct=len(set().union(*(positive[k] for k in keys)))
    output={"basis":BASIS,"scope":categories,"history_start":start.isoformat(),
            "history_end_exclusive":current.isoformat(),"forecast_start":shift_month(today,1).isoformat(),
            "forecast_end_exclusive":shift_month(today,1+months).isoformat(),"horizon_months":months,
            "observed_months":observed,"work_order_count":distinct,"known_open_commitment_cents":commitments,
            "commitments_added_to_estimate":False,"scenario_cents":None,"observed_low_scenario_cents":None,
            "observed_high_scenario_cents":None,"median_monthly_cents":None,"external_actions":False}
    if any(r["net_cents"] is None or r["net_cents"]<0 for r in observed) or distinct<WINDOW:
        return output|{"status":"insufficient_history","reason":"Need six complete calendar months with positive verified posting evidence in each, six distinct work orders, and no negative net month. Missing records are not zero spending."}
    ordered=sorted(r["net_cents"] for r in observed)
    # Exact integer round-half-up; round the scenario once, not each month.
    twice_median=ordered[2]+ordered[3]
    return output|{"status":"illustrative_scenario","reason":"Median of six observed monthly net postings multiplied by the horizon. This is a constant-rate scenario, not a trend or confidence interval. Observed records do not prove complete accounting coverage.",
                   "median_monthly_cents":(twice_median+1)//2,"scenario_cents":(twice_median*months+1)//2,
                   "observed_low_scenario_cents":ordered[0]*months,"observed_high_scenario_cents":ordered[-1]*months}

def collect_forecast(store,actor,*,months,category="all",today=None):
    """Only exact stored source, posting and approval evidence may enter the forecast."""
    if category not in {"all",*_ALIASES} or type(months) is not int or months not in HORIZONS:
        raise HTTPException(422,"Choose a supported service category and one, three or twelve months.")
    today=today or datetime.now(timezone.utc).date()
    def failure(reason):
        return estimate_from_records([],today=today,months=months,commitments=None,categories=category)|{
            "status":"evidence_unavailable","reason":reason}
    with store.tx() as db:
        store._staff(db,actor,"manager")
        try:
            if audit.verify(db)["status"]=="integrity_failure":raise ValueError("Audit continuity failed.")
            events={}
            for e in db.execute("SELECT * FROM vi_invoice_audit_chain WHERE action='simulated_post'"):
                if e["target"] in events:raise ValueError("Duplicate posting event.")
                events[e["target"]]=dict(e)
            postings=[dict(x)|{"billing":"full","credit_key":None,"credit_revision":None} for x in db.execute("SELECT * FROM vi_invoice_postings")]
            postings += [dict(x) for x in db.execute("SELECT * FROM vi_invoice_allocated_postings")]
            if len(postings)!=len(events) or {r["revision"] for r in postings}!=set(events):
                raise ValueError("Posting rows and audit events differ.")
            work_categories={}
            def scope(ticket):
                if ticket not in work_categories:
                    state=store.graph.get_state({"configurable":{"thread_id":ticket}}).values
                    cat=report_category(state.get("facility_category"),state.get("contract_service_id"))
                    if not state.get("portal_owner") or (category!="all" and cat not in _ALIASES):
                        raise ValueError("Work-order classification is missing.")
                    work_categories[ticket]=cat
                return category=="all" or work_categories[ticket]==category
            records=[];gross=defaultdict(int);approved={}
            def quote(rev):
                if rev not in approved:
                    draft=db.execute("SELECT * FROM vi_drafts WHERE revision=?",(rev,)).fetchone()
                    if not draft:raise ValueError("Quote source missing.")
                    head,q,_=store._historical_quote_for_followup(db,draft)
                    if store._legacy_conflict(head["ticket_id"]):raise ValueError("Parallel legacy ledger record requires reconciliation.")
                    approved[rev]=(head,q)
                return approved[rev]
            for post in postings:
                rev=post["revision"]
                row=db.execute("SELECT * FROM vi_invoice_versions WHERE revision=?",(rev,)).fetchone()
                if not row:raise ValueError("Posted invoice source missing.")
                msg=store._source(db,row["message_id"]);inv=_fields(msg["document"],"invoice")
                head,q=quote(row["quote_revision"])
                meta=(inv["billing"],inv["credit_key"],inv["credit_revision"])
                expected=store._revision(row["invoice_key"],row["version"],row["message_id"],msg["document_sha"],
                    head["revision"],inv["claimed"],inv["computed"],head["amount_cents"],inv["Scope code"],meta)
                signed=-post["cents"] if post["billing"]=="credit" else post["cents"]
                if (expected!=rev or meta!=store._billing(db,rev) or meta!=(post["billing"],post["credit_key"],post["credit_revision"])
                    or post["invoice_key"]!=row["invoice_key"] or post["quote_revision"]!=row["quote_revision"] or
                    post["ticket_id"]!=head["ticket_id"] or msg["ticket_id"]!=head["ticket_id"] or msg["vendor_id"]!=head["vendor_id"] or
                    inv["Work order"]!=head["ticket_id"] or inv["Vendor ID"]!=head["vendor_id"] or inv["Scope code"]!=q["Scope code"]
                    or post["cents"]!=inv["claimed"] or inv["claimed"]!=inv["computed"] or row["claimed_cents"]!=inv["claimed"] or
                    row["quote_cents"]!=head["amount_cents"] or row["document_sha"]!=msg["document_sha"]):
                    raise ValueError("Posting differs from verified document.")
                report=store._report(row)
                votes=store._invoice_decisions(db,rev)
                if (not report or (post["report_id"],post["report_digest"])!=(report["report_id"],report["digest"])
                    or set(votes)!={"recommend","approve"} or votes["recommend"]["actor"]==votes["approve"]["actor"]
                    or any((v["report_id"],v["report_digest"])!=(report["report_id"],report["digest"]) for v in votes.values())):
                    raise ValueError("Verified work or independent review evidence differs.")
                event=events[rev];data=json.loads(event["data_json"])
                if (data.get("invoice_key"),data.get("quote_revision"),data.get("report_id"),data.get("cents"),event["actor"])!=(
                    post["invoice_key"],post["quote_revision"],post["report_id"],signed,post["actor"]):
                    raise ValueError("Posting differs from the audit event.")
                t=datetime.fromisoformat(event["at_utc"]);p=datetime.fromisoformat(post["at_utc"])
                if (t.tzinfo is None or p.tzinfo is None or abs((t-p).total_seconds())>10 or t.astimezone(timezone.utc).date()>today
                    or t<datetime.fromisoformat(report["submitted_at"]) or any(t<datetime.fromisoformat(v["at_utc"]) for v in votes.values())):
                    raise ValueError("Posting timestamp cannot be verified.")
                if signed>0:gross[post["quote_revision"]]+=signed
                if scope(post["ticket_id"]):
                    records.append({"date":t.astimezone(timezone.utc).date(),"cents":signed,"ticket_id":post["ticket_id"]})
            # Check credit targets and caps independently of posting totals.
            by_key={r["invoice_key"]:r for r in postings};credits=defaultdict(int)
            for post in postings:
                if post["billing"]=="credit":
                    prior=by_key.get(post["credit_key"])
                    if not prior or prior["billing"]=="credit" or prior["revision"]!=post["credit_revision"] or prior["quote_revision"]!=post["quote_revision"] or prior["ticket_id"]!=post["ticket_id"]:
                        raise ValueError("Credit target differs.")
                    credits[prior["invoice_key"]]+=post["cents"]
                    if credits[prior["invoice_key"]]>prior["cents"]:raise ValueError("Credit exceeds original posting.")
            commitments=0;seen=set()
            for c in db.execute("SELECT * FROM vi_invoice_commitments"):
                head,_=quote(c["quote_revision"]);seen.add(c["quote_revision"])
                if c["ticket_id"]!=head["ticket_id"] or c["cents"]!=head["amount_cents"] or gross[c["quote_revision"]]>c["cents"]:
                    raise ValueError("Commitment differs from approved quote or gross allocation exceeds it.")
                if scope(c["ticket_id"]):commitments+=c["cents"]-gross[c["quote_revision"]]
            if set(gross)-seen:raise ValueError("Posting without commitment.")
            return estimate_from_records(records,today=today,months=months,commitments=commitments,categories=category)
        except (HTTPException,ValueError,TypeError,KeyError,IndexError,sqlite3.Error,OSError):
            return failure("Some recorded posting, quote, verified work, commitment or audit evidence could not be reconciled. Review the ledger before estimating.")

def answer_forecast(question,store,actor):
    from .spending import _answer,_UNSUPPORTED
    from ..agents.evidence_resolution import LookupOutcome
    import re
    categories=[k for k,pattern in _ALIASES.items() if re.search(pattern,question,re.I)]
    if len(categories)>1 or _UNSUPPORTED.search(question) or re.search(r"\bfiscal\b",question,re.I):
        return _answer("I can't give a reliable spending forecast for that requested breakdown. Choose all Facilities or one service category and one, three or twelve full future months.",LookupOutcome.CLARIFY)
    if re.search(r"\b(?:next|coming|upcoming)\s+(?:calendar\s+)?year\b|\b(?:next|coming)\s+(?:12|twelve)\s+months\b",question,re.I):months=12
    elif re.search(r"\b(?:next|coming|upcoming)\s+quarter\b|\b(?:next|coming)\s+(?:3|three)\s+months\b",question,re.I):months=3
    elif re.search(r"\b(?:next|coming|upcoming)\s+month\b|\b(?:next|coming)\s+(?:1|one)\s+month\b",question,re.I):months=1
    else:return _answer("I can't give a reliable spending forecast without a supported horizon. Do you mean the next full month, next three full months, or next twelve full months?",LookupOutcome.CLARIFY)
    result=collect_forecast(store,actor,months=months,category=categories[0] if categories else "all")
    def money(c):return "unavailable" if c is None else f"${c/100:,.2f}"
    scope=_LABELS.get(result["scope"],result["scope"]) if result["scope"]!="all" else "all Facilities"
    lead=f"Fictional offline invoice ledger only, {scope}. The undated budget snapshot, legacy demo payments and real cash flow are excluded. "
    commitment="Known recorded open commitment: "+money(result["known_open_commitment_cents"])+". This is separate; timing and overlap are unknown, so it is not added to the estimate."
    if result["status"]!="illustrative_scenario":
        reply="I can't give a reliable spending forecast. "+lead+result["reason"]+" "+commitment
        outcome=LookupOutcome.MISSING
    else:
        reply=lead+f"Illustrative {months}-month scenario: {money(result['scenario_cents'])}, based on six complete months from {result['history_start']} before {result['history_end_exclusive']}. "
        reply+=f"Monthly median {money(result['median_monthly_cents'])}; observed-low/high scenarios {money(result['observed_low_scenario_cents'])} to {money(result['observed_high_scenario_cents'])}. Not a trend or confidence interval. "+commitment
        outcome=LookupOutcome.MATCH
    return _answer(reply,outcome)|{"forecast":result}
