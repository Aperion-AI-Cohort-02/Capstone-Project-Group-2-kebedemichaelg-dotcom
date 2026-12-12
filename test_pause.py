"""Step 5 smoke test: watch the graph pause, then resume it.

Run from the repo folder:  python test_pause.py
Use a fresh work-order ID each run, or delete checkpoints.sqlite first.
Otherwise the graph picks up where the last run stopped — that is the
checkpoint working, not a bug.
"""

from langgraph.types import Command

from graph import build_graph

graph = build_graph()
config = {"configurable": {"thread_id": "WO-TEST-001"}}

start = {
    "work_order_id": "WO-TEST-001",
    "employee_request": "Conference room too hot, Building A Room 204",
}

print("--- Run 1: start the ticket ---")
result = graph.invoke(start, config)

if "__interrupt__" in result:
    print("PAUSED at the manager's desk. The graph is waiting.")
    print("Interrupt says:", result["__interrupt__"])
else:
    print("Did NOT pause. State:", result)

print("--- Run 2: manager approves, resume ---")
final = graph.invoke(Command(resume=True), config)
print("manager_approved:", final.get("manager_approved"))
print("budget_status:", final.get("budget_status"))
print("ticket_status:", final.get("ticket_status"))
print("DONE - ticket ran to the end after approval.")