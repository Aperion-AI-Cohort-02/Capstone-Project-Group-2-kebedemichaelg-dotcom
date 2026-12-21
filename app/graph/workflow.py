"""LangGraph wiring for the workflow.

    START -> analyze -> decide -> draft -> await_manager -> execute -> END

await_manager calls interrupt(): the graph pauses, the checkpointer saves the
state under the work order ID (thread_id), and the run resumes only with a
manager decision (Command(resume=...)). The step functions live in nodes.py.
"""

from __future__ import annotations

import functools
import operator
from typing import Annotated, Any, TypedDict

from app.graph import nodes


class WorkflowState(TypedDict, total=False):
    work_order_id: str
    input: dict[str, Any]
    as_of: str
    context: dict[str, Any]
    facts: dict[str, Any] | None
    error: str | None
    recommendation: dict[str, Any]
    proposals: dict[str, Any]
    decision: dict[str, Any]
    outcome: dict[str, Any]
    trace: Annotated[list[dict[str, Any]], operator.add]


def build_graph(deps: nodes.Deps, checkpointer: Any):
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    def await_manager(state: WorkflowState) -> dict[str, Any]:
        decision = interrupt(nodes.approval_request(state))
        return {"decision": decision}

    g = StateGraph(WorkflowState)
    g.add_node("analyze", lambda s: nodes.analyze(s, deps))
    g.add_node("decide", lambda s: nodes.decide(s, deps))
    g.add_node("draft", lambda s: nodes.draft(s, deps))
    g.add_node("await_manager", await_manager)
    g.add_node("execute", lambda s: nodes.execute(s, deps))
    g.add_edge(START, "analyze")
    g.add_edge("analyze", "decide")
    g.add_edge("decide", "draft")
    g.add_edge("draft", "await_manager")
    g.add_edge("await_manager", "execute")
    g.add_edge("execute", END)
    return g.compile(checkpointer=checkpointer)


@functools.cache
def langgraph_available() -> bool:
    # Cached on purpose: after a failed import, Python keeps the half-loaded package,
    # so a second attempt "succeeds" with a broken LangGraph. Only the first answer is true.
    try:
        import langgraph.graph  # noqa: F401
        import langgraph.types  # noqa: F401
    except Exception:  # ImportError, or a DLL blocked by the OS
        return False
    return True
