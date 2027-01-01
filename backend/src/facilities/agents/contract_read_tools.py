"""Explicit internal least-privilege boundary for the contract specialist.
Neither route is delegated to the model. Server authorization precedes this
internal retrieval. The registry never exposes a write or external action.
"""
from datetime import date
from fastapi import HTTPException

def contract_tool_schema():
    return ({"name":"retrieve_contract","mode":"read_only","parameters":("category","building","today")},
            {"name":"cite_clause","mode":"read_only","parameters":("document_id","clause_id")})

def retrieve_contract(*,category,building,today):
    from planned_contracts import list_planned_contracts
    try:date.fromisoformat(today)
    except (TypeError,ValueError):raise HTTPException(422,"Invalid contract lookup date.") from None
    return [r for r in list_planned_contracts() if r["category"]==category and r["effective_date"]<=today<=r["expires_on"] and (not building or r["site"].casefold()==("Building "+building).casefold())]

def cite_clause(*,document_id,clause_id):
    from planned_contracts import find_planned_clauses,read_planned_contract_pdf
    if not read_planned_contract_pdf(document_id):return None
    return [row for row in find_planned_clauses(document_id,{clause_id}) if row[1]==clause_id]

def invoke_contract_tool(name,**arguments):
    allowed={"retrieve_contract":retrieve_contract,"cite_clause":cite_clause}
    if name not in allowed:
        raise HTTPException(403,"The contract specialist is read-only; action denied.")
    try:return allowed[name](**arguments)
    except TypeError:raise HTTPException(422,"Contract tool arguments do not match its read-only schema.") from None
