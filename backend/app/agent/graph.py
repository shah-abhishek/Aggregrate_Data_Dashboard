"""
LangGraph StateGraph for the agentic RAG pipeline.

Graph topology:
  START → route_intent → [conditional]
    "discovery"  → discovery_chat → guardrail → checkpoint_store → END
    "calculator" → retrieve → cot_generate → guardrail → checkpoint_store → END
    "sql"        → retrieve → counterfactual_branch → cot_generate → guardrail → checkpoint_store → END
    "semantic"   → retrieve → counterfactual_branch → cot_generate → guardrail → checkpoint_store → END
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.agent.state import AgentState
from app.agent.nodes import (
    checkpoint_store,
    cot_generate,
    counterfactual_branch,
    guardrail,
    retrieve,
    route_intent,
    discovery_chat,
)

def _top_level_router(state: AgentState) -> str:
    """Decide whether to go to discovery_chat or retrieve based on intent."""
    intent = state.get("intent", "semantic")
    if intent == "discovery":
        return "discovery_chat"
    return "retrieve"


def _intent_router(state: AgentState) -> str:
    """Conditional edge: decides whether to skip counterfactual_branch for calculator intent."""
    intent = state.get("intent", "semantic")
    if intent in {"calculator", "trend_analysis", "comparison_analysis", "aggregation_query"}:
        return "skip_cf"
    return "full_cf"


def build_graph() -> StateGraph:
    """Construct and compile the agentic reasoning graph."""
    graph = StateGraph(AgentState)

    # Register nodes
    graph.add_node("route_intent", route_intent)
    graph.add_node("discovery_chat", discovery_chat)
    graph.add_node("retrieve", retrieve)
    graph.add_node("counterfactual_branch", counterfactual_branch)
    graph.add_node("cot_generate", cot_generate)
    graph.add_node("guardrail", guardrail)
    graph.add_node("checkpoint_store", checkpoint_store)

    # Edges
    graph.add_edge(START, "route_intent")
    
    # Top-level branch after intent routing
    graph.add_conditional_edges(
        "route_intent",
        _top_level_router,
        {
            "discovery_chat": "discovery_chat",
            "retrieve": "retrieve",
        },
    )

    # After retrieve, branch:
    #   calculator: skip CF branch (latency saving)
    #   semantic/sql: full CF analysis
    graph.add_conditional_edges(
        "retrieve",
        _intent_router,
        {
            "skip_cf": "cot_generate",
            "full_cf": "counterfactual_branch",
        },
    )

    graph.add_edge("counterfactual_branch", "cot_generate")
    graph.add_edge("cot_generate", "guardrail")
    graph.add_edge("discovery_chat", "guardrail")
    graph.add_edge("guardrail", "checkpoint_store")
    graph.add_edge("checkpoint_store", END)

    return graph.compile()


# Module-level compiled graph — built once and reused
_compiled_graph = None


def get_graph():
    """Return the singleton compiled graph, building it on first call."""
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_graph()
    return _compiled_graph
