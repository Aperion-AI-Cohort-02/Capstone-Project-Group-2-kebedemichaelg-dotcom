"""LangGraph coordinator (workstream: AI & graph).

Plan:
- State keyed by work_order_id, persisted with a SQLite checkpointer (settings.checkpoint_path).
- Nodes: load_record -> extract_facts (ticket/reply specialist) -> retrieve_clauses (contract
  specialist) -> validate (Python: coverage, open approvals, budget impact) -> propose_action
  -> interrupt for manager approval -> guarded write via app.guards.approvals.execute_once.
- Code chooses the next allowed step; the model only interprets and drafts.
"""
