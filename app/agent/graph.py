from __future__ import annotations
import os
from typing import Callable, Any
from langgraph.graph import StateGraph, START, END

from app.agent.state import AgentState
from app.agent.nodes.planner import make_planner
from app.agent.nodes.executor import make_executor
from app.agent.nodes.validator import make_validator
from app.agent.nodes.meta_tool_handler import make_meta_tool_handler
from app.agent.nodes.synthesizer import make_synthesizer
from app.agent.routers import (
    decide_after_planner,
    decide_after_executor,
    decide_after_validator,
    decide_after_meta,
)


def default_llm_factory():
    from langchain_google_genai import ChatGoogleGenerativeAI
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    return ChatGoogleGenerativeAI(model="gemini-2.5-flash", google_api_key=api_key)


def edge(decider):
    return lambda state: decider(state).next_node


def build_graph(checkpointer, llm_factory: Callable[[], Any] = default_llm_factory):
    g = StateGraph(AgentState)
    g.add_node("planner", make_planner(llm_factory))
    g.add_node("executor", make_executor(llm_factory))
    g.add_node("validator", make_validator(llm_factory))
    g.add_node("meta_tool_handler", make_meta_tool_handler(llm_factory))
    g.add_node("synthesizer", make_synthesizer(llm_factory))

    g.add_edge(START, "planner")
    g.add_conditional_edges(
        "planner",
        edge(decide_after_planner),
        {"executor": "executor", "meta_tool_handler": "meta_tool_handler", "synthesizer": "synthesizer"},
    )
    g.add_conditional_edges(
        "executor",
        edge(decide_after_executor),
        {"executor": "executor", "validator": "validator", "meta_tool_handler": "meta_tool_handler", "synthesizer": "synthesizer"},
    )
    g.add_conditional_edges(
        "validator",
        edge(decide_after_validator),
        {"executor": "executor", "planner": "planner", "meta_tool_handler": "meta_tool_handler", "synthesizer": "synthesizer"},
    )
    g.add_conditional_edges(
        "meta_tool_handler",
        edge(decide_after_meta),
        {"planner": "planner", "executor": "executor", "validator": "validator", "synthesizer": "synthesizer"},
    )
    g.add_edge("synthesizer", END)

    return g.compile(checkpointer=checkpointer)
