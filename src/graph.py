"""LangGraph wiring.

  fetch_tasks ──► has_tasks? ──no──► END
                     │ yes
                     ▼
                  triage ──► has_actionable? ──no──► persist ──► END
                                  │ yes
                                  ▼
                                 work ──► persist ──► END

The outer poll loop lives in cli.run; the graph itself is single-shot.
"""

from __future__ import annotations

from langgraph.graph import END, StateGraph

from .config import settings
from .nodes import Nodes
from .providers import build_provider
from .state import CodecrewState
from .storage import Database, TaskMemory


def build_app():
    cfg = settings()
    provider = build_provider()
    db = Database(cfg.db_path)
    memory = TaskMemory(cfg.memory_path)
    nodes = Nodes(provider=provider, db=db, memory=memory)

    g = StateGraph(CodecrewState)
    g.add_node("fetch_tasks", nodes.fetch_tasks)
    g.add_node("triage", nodes.triage)
    g.add_node("work", nodes.work)
    g.add_node("persist", nodes.persist)

    g.set_entry_point("fetch_tasks")
    g.add_conditional_edges("fetch_tasks", Nodes.has_tasks, {"triage": "triage", "end": END})
    g.add_conditional_edges("triage", Nodes.has_actionable, {"work": "work", "persist": "persist"})
    g.add_edge("work", "persist")
    g.add_edge("persist", END)

    return g.compile()
