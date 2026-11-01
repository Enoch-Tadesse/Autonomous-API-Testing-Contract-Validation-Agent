import os
import re
from pathlib import Path
import pytest
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_graph
from app.agent.routers import (
    decide_after_planner,
    decide_after_executor,
    decide_after_validator,
    decide_after_meta,
)


def dummy_llm_factory():
    from tests.conftest import FakeChatModel
    return FakeChatModel()


def test_graph_exposes_exactly_five_nodes_plus_start_end():
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=dummy_llm_factory)
    drawable_graph = graph.get_graph()

    agent_nodes = {"planner", "executor", "validator", "meta_tool_handler", "synthesizer"}
    all_nodes = set(drawable_graph.nodes.keys())
    
    # Check that all 5 agent nodes exist
    assert agent_nodes.issubset(all_nodes)
    # Check that only the 5 agent nodes + start + end exist
    assert all_nodes == agent_nodes.union({"__start__", "__end__"})


def test_conditional_and_unconditional_edges():
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=dummy_llm_factory)
    drawable = graph.get_graph()

    # The only unconditional edges must be __start__ -> planner and synthesizer -> __end__
    unconditional_edges = [(e.source, e.target) for e in drawable.edges if not e.conditional]
    assert len(unconditional_edges) == 2
    assert ("__start__", "planner") in unconditional_edges
    assert ("synthesizer", "__end__") in unconditional_edges

    # Conditional edges must leave planner, executor, validator, meta_tool_handler
    conditional_sources = {e.source for e in drawable.edges if e.conditional}
    expected_sources = {"planner", "executor", "validator", "meta_tool_handler"}
    assert conditional_sources == expected_sources


def test_edge_mappings_match_router_legal_returns():
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=dummy_llm_factory)
    drawable = graph.get_graph()

    # 4 conditional source nodes
    cond_sources = {e.source for e in drawable.edges if e.conditional}
    assert cond_sources == {"planner", "executor", "validator", "meta_tool_handler"}

    # Targets for each source node match router legal returns
    planner_targets = {e.target for e in drawable.edges if e.conditional and e.source == "planner"}
    assert planner_targets == {"executor", "meta_tool_handler", "synthesizer"}

    executor_targets = {e.target for e in drawable.edges if e.conditional and e.source == "executor"}
    assert executor_targets == {"executor", "validator", "meta_tool_handler", "synthesizer"}

    validator_targets = {e.target for e in drawable.edges if e.conditional and e.source == "validator"}
    assert validator_targets == {"executor", "planner", "meta_tool_handler", "synthesizer"}

    meta_targets = {e.target for e in drawable.edges if e.conditional and e.source == "meta_tool_handler"}
    assert meta_targets == {"planner", "executor", "validator", "synthesizer"}



def test_forbidden_apis_grep():
    repo_root = Path(__file__).resolve().parents[2]
    forbidden = ["create_react_agent", "MessagesState"]

    for pattern in forbidden:
        regex = re.compile(rf"\b{pattern}\b")
        for py_path in (repo_root / "app").rglob("*.py"):
            content = py_path.read_text(encoding="utf-8")
            matches = regex.findall(content)
            assert not matches, f"Forbidden API '{pattern}' found in {py_path}"
