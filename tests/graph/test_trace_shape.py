from __future__ import annotations
import pytest
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_graph
from app.agent.state import AgentState, Budget, SubTask, TestCase, Expectation
from app.report.builder import PlannerOutput, ReportNarrative
from app.validation.semantic import SemanticVerdict
from tests.conftest import FakeChatModel


async def run_and_collect_visited(graph, initial_state: dict, config: dict):
    visited = []
    async for output in graph.astream(initial_state, config=config, stream_mode="updates"):
        for node_name in output.keys():
            visited.append(node_name)
    snapshot = await graph.aget_state(config)
    return visited, snapshot.values


@pytest.mark.asyncio
async def test_trace_shape_timeout_plus_radius_scenario(target_api, monkeypatch):
    """
    tests/graph/test_trace_shape.py asserting the sequence: failure, critique, replan, recovery in order.
    Real run against BUG_RADIUS_MIN with FAULT_TIMEOUT_ONCE enabled.
    """
    model = FakeChatModel(queue=[
        # Planner output for initial ordering
        PlannerOutput(tasks_order=["t_radius"], rationale="Test radius boundary"),
        # Semantic verdicts for executed requests
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified radius boundary behavior"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified radius boundary follow-up"),
        # Report narrative
        ReportNarrative(summary="Discovered radius boundary contract violation after timeout recovery", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_radius",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Verify nearby radius min boundary",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41, "radius": -100},
            expectation=Expectation(status_codes=[400], basis="documented"),
        ),
    )

    initial_state: AgentState = {
        "run_id": "run_trace_shape",
        "base_url": "http://testserver",
        "config": {
            "base_url": "http://testserver",
            "interactive": False,
            "allow_mutating": False,
            "max_steps": 30,
            "max_tool_calls": 30,
            "max_retries_per_tool": 2,
            "max_attempts_per_task": 4,
            "max_replans": 3,
            "max_wall_clock_s": 30,
            "request_timeout_s": 1.0,
            "backoff_base_s": 0.0,
        },
        "spec": None,
        "plan": {"t_radius": task},
        "plan_dirty": False,
        "current_task_id": "t_radius",
        "selected_tool": "http_request",
        "tool_args": {},
        "last_exec": None,
        "tool_calls": [],
        "tool_evidence": {},
        "claims": [],
        "validation": None,
        "critique_feedback": [],
        "hypotheses": {},
        "findings": {},
        "retry_count": {},
        "tool_health": {},
        "budget": Budget(
            max_steps=30,
            max_tool_calls=30,
            max_retries_per_tool=2,
            max_attempts_per_task=4,
            max_replans=3,
            max_wall_clock_s=30,
        ),
        "pending_meta": None,
        "meta_result": None,
        "clarifications": [],
        "decision_log": [],
        "status": "running",
    }

    # Run against BUG_RADIUS_MIN with FAULT_TIMEOUT_ONCE
    async with target_api(bugs=["BUG_RADIUS_MIN"], faults=["FAULT_TIMEOUT_ONCE"]) as client:
        from app.tools import http_request
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        cfg = {"configurable": {"thread_id": "thread_trace_shape"}}
        visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    # Assert trace shape: decision log contains failure, critique, replan, recovery in order
    decision_log = final_state.get("decision_log", [])
    assert len(decision_log) > 0

    decisions = [d.decision for d in decision_log]
    reasons = [d.reason.lower() for d in decision_log]
    combined_trace = [f"{d.node}:{d.decision}:{d.reason.lower()}" for d in decision_log]

    # Look for indices of failure, critique, replan, and recovery
    # 1. Failure: either status timeout or retry decision
    fail_idx = -1
    for i, t in enumerate(combined_trace):
        if "timeout" in t or "failure" in t or "retry" in t:
            fail_idx = i
            break
    assert fail_idx != -1, f"Failure not found in trace: {combined_trace}"

    # 2. Critique: validator node logging a critique / validation decision after failure
    critique_idx = -1
    for i in range(fail_idx, len(combined_trace)):
        if "validator" in combined_trace[i] and ("critique" in combined_trace[i] or "validate" in combined_trace[i]):
            critique_idx = i
            break
    assert critique_idx != -1, f"Critique not found in trace after failure: {combined_trace}"

    # 3. Replan: replan or task adjustment decision
    replan_idx = -1
    for i in range(critique_idx, len(combined_trace)):
        if "replan" in combined_trace[i] or "planner" in combined_trace[i] or "adjust" in combined_trace[i]:
            replan_idx = i
            break
    assert replan_idx != -1, f"Replan not found in trace after critique: {combined_trace}"

    # 4. Recovery: executor successfully executes recovered task or retry
    recovery_idx = -1
    for i in range(replan_idx, len(combined_trace)):
        if "executor" in combined_trace[i] or "complete" in combined_trace[i]:
            recovery_idx = i
            break
    assert recovery_idx != -1, f"Recovery not found in trace after replan: {combined_trace}"

    assert fail_idx <= critique_idx <= replan_idx <= recovery_idx
