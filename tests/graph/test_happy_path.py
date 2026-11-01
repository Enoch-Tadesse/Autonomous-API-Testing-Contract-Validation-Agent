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
async def test_happy_path_linear_success_sequence(target_api, monkeypatch):
    # 2 subtasks, both succeed on normal 200 endpoint
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "Test API", "version": "1.0.0"},
        "paths": {
            "/v1/restaurants/nearby": {
                "get": {
                    "operationId": "getNearby",
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/v1/restaurants/{id}": {
                "get": {
                    "operationId": "getById",
                    "responses": {"200": {"description": "OK"}},
                }
            }
        }
    }

    # Model responses:
    # 1. PlannerOutput for prioritizing tasks
    # 2. SemanticVerdict for task 1
    # 3. SemanticVerdict for task 2
    # 4. ReportNarrative for synthesizer
    model = FakeChatModel(queue=[
        PlannerOutput(tasks_order=["task_nearby", "task_restaurant"], rationale="Order nearby first then restaurant"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Nearby check returned 200"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Restaurant check returned 200"),
        ReportNarrative(summary="Both nearby and restaurant endpoints passed validation.", recommendations=[]),
    ])

    llm_factory = lambda: model

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=llm_factory)

    initial_state: AgentState = {
        "run_id": "run_happy_01",
        "base_url": "http://testserver",
        "config": {
            "base_url": "http://testserver",
            "interactive": False,
            "allow_mutating": False,
            "max_steps": 20,
            "max_tool_calls": 20,
            "max_retries_per_tool": 2,
            "max_attempts_per_task": 4,
            "max_replans": 2,
            "max_wall_clock_s": 30,
            "request_timeout_s": 5.0,
            "backoff_base_s": 0.0,
        },
        "spec": spec,
        "plan": {
            "task_nearby": SubTask(
                id="task_nearby",
                endpoint="/v1/restaurants/nearby",
                category="schema",
                description="Verify nearby returns 200",
                test_case=TestCase(
                    method="GET",
                    path="/v1/restaurants/nearby",
                    query={"lat": 37.77, "lng": -122.41},
                    expectation=Expectation(status_codes=[200]),
                ),
            ),
            "task_restaurant": SubTask(
                id="task_restaurant",
                endpoint="/v1/restaurants/rest_000",
                category="schema",
                description="Verify restaurant by id returns 200",
                test_case=TestCase(
                    method="GET",
                    path="/v1/restaurants/rest_000",
                    expectation=Expectation(status_codes=[200]),
                ),
            ),
        },

        "plan_dirty": False,
        "current_task_id": None,
        "selected_tool": None,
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
            max_steps=20,
            max_tool_calls=20,
            max_replans=2,
            max_wall_clock_s=30,
        ),
        "pending_meta": None,
        "meta_result": None,
        "clarifications": [],
        "decision_log": [],
        "status": "running",
    }

    async with target_api() as client:
        # Patch http_request to use test client
        from app.tools import http_request
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        config = {"configurable": {"thread_id": "thread_happy_01"}}
        visited, final_state = await run_and_collect_visited(graph, initial_state, config)

    # 1. Expected visited sequence: planner -> executor -> validator -> executor -> validator -> synthesizer
    assert visited == ["planner", "executor", "validator", "executor", "validator", "synthesizer"]

    # 2. Decision log fidelity: every node except synthesizer logs next_node matching the actual next node
    log = final_state.get("decision_log", [])
    assert len(log) == len(visited)
    for i in range(len(visited) - 1):
        assert log[i].next_node == visited[i + 1]

    # 3. Final status is complete
    assert final_state["status"] == "complete"

    # 4. Deterministic checks exist for all executed tasks
    assert len(final_state.get("tool_calls", [])) == 2
    assert len(final_state.get("tool_evidence", {})) == 2
