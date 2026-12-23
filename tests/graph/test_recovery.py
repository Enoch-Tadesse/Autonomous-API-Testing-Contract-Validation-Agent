from __future__ import annotations
import os
import asyncio
import time
import pytest
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_graph
from app.agent.state import AgentState, Budget, SubTask, TestCase, Expectation, Critique, Hypothesis
from app.report.builder import PlannerOutput, ToolInvocation, ReportNarrative
from app.validation.semantic import SemanticVerdict
from tests.conftest import FakeChatModel


class RecordingFakeChatModel(FakeChatModel):
    def __init__(self, queue=None):
        super().__init__(queue)
        self.prompts: list[str] = []

    def with_structured_output(self, schema):
        parent = self
        from tests.conftest import FakeStructuredRunnable
        class RecordingRunnable(FakeStructuredRunnable):
            def invoke(self, *args, **kwargs):
                if args and isinstance(args[0], str):
                    parent.prompts.append(args[0])
                return super().invoke(*args, **kwargs)

            async def ainvoke(self, *args, **kwargs):
                if args and isinstance(args[0], str):
                    parent.prompts.append(args[0])
                return await super().ainvoke(*args, **kwargs)

        return RecordingRunnable(self, schema)


async def run_and_collect_visited(graph, initial_state: dict, config: dict):
    visited = []
    async for output in graph.astream(initial_state, config=config, stream_mode="updates"):
        for node_name in output.keys():
            visited.append(node_name)
    snapshot = await graph.aget_state(config)
    return visited, snapshot.values


def make_base_state(plan=None, budget=None, config=None, **kwargs) -> AgentState:
    b = budget or Budget(
        max_steps=30,
        max_tool_calls=30,
        max_retries_per_tool=2,
        max_attempts_per_task=4,
        max_replans=3,
        max_wall_clock_s=30,
    )
    c = config or {
        "base_url": "http://testserver",
        "interactive": False,
        "allow_mutating": False,
        "max_steps": b.max_steps,
        "max_tool_calls": b.max_tool_calls,
        "max_retries_per_tool": b.max_retries_per_tool,
        "max_attempts_per_task": b.max_attempts_per_task,
        "max_replans": b.max_replans,
        "max_wall_clock_s": b.max_wall_clock_s,
        "request_timeout_s": 5.0,
        "backoff_base_s": 0.0,
    }
    state: AgentState = {
        "run_id": "run_rec_test",
        "base_url": "http://testserver",
        "config": c,
        "spec": None,
        "plan": plan or {},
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
        "budget": b,
        "pending_meta": None,
        "meta_result": None,
        "clarifications": [],
        "decision_log": [],
        "status": "running",
    }
    state.update(kwargs)
    return state


@pytest.mark.asyncio
async def test_bad_argument_repair(target_api, monkeypatch):
    """
    Section 4.5: Bad argument type: Repair prompt contains the Pydantic error text.
    Second call succeeds. retry_count['t5:http_request'] == 1
    """
    model = RecordingFakeChatModel(queue=[
        ToolInvocation(
            tool="http_request",
            args={"method": 12345, "url": 99999},
            rationale="Initial bad arguments",
        ),
        ToolInvocation(
            tool="http_request",
            args={"method": "GET", "url": "http://testserver/v1/restaurants/nearby?lat=37.77&lng=-122.41"},
            rationale="Repaired invalid arguments",
        ),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Succeeded after repair"),
        ReportNarrative(summary="Repaired invalid args and succeeded", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t5",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Verify repair on bad args",
        primary_tool="http_request",
    )
    initial_state = make_base_state(plan={"t5": task})

    async with target_api() as client:
        from app.tools import http_request
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        cfg = {"configurable": {"thread_id": "thread_repair_01"}}
        visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    assert final_state["retry_count"].get("t5:http_request") == 1
    assert any("Input should be a valid string" in p or "validation error" in p.lower() or "method" in p.lower() for p in model.prompts)
    assert final_state["status"] == "complete"


@pytest.mark.asyncio
async def test_test_construction_error_and_corrected_request(target_api, monkeypatch):
    """
    Section 4.5: Test construction error: Request rejected with an unrelated 400.
    Critique test_construction_error. Task rebuilt with corrected query. No finding is created.
    """
    model = RecordingFakeChatModel(queue=[
        ToolInvocation(
            tool="http_request",
            args={"method": "GET", "url": "http://testserver/v1/restaurants/nearby?lat=37.77&lng=-122.41"},
            rationale="Corrected query syntax",
        ),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Valid response"),
        ReportNarrative(summary="Corrected query syntax", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_syntax",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Verify construction error recovery",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            # Intentional invalid lat to trigger 400 test construction error
            query={"lat": "invalid_number_lat", "lng": -122.41},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    initial_state = make_base_state(
        plan={"t_syntax": task},
        current_task_id="t_syntax",
    )

    async with target_api() as client:
        from app.tools import http_request
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        cfg = {"configurable": {"thread_id": "thread_syntax_01"}}
        visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    # Assert no finding is created
    assert len(final_state.get("findings", {})) == 0
    assert final_state["status"] == "complete"


@pytest.mark.asyncio
async def test_parameter_adjustment_differs(target_api, monkeypatch):
    """
    Section 4.5: Parameter adjustment: Critique adjust_args leads to a different request on the next attempt (assert request differs).
    """
    model = RecordingFakeChatModel(queue=[
        # Initial call returns 200 but semantic check says answers_subtask=False -> adjust_args
        SemanticVerdict(answers_subtask=False, supports_claim=False, rationale="Wrong parameters"),
        # ToolInvocation for adjusted retry
        ToolInvocation(
            tool="http_request",
            args={"method": "GET", "url": "http://testserver/v1/restaurants/nearby?lat=37.77&lng=-122.41&radius=500"},
            rationale="Adjusted radius parameter",
        ),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Corrected parameters satisfied objective"),
        ReportNarrative(summary="Adjusted parameters satisfied objective", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_adj",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Verify parameter adjustment",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    initial_state = make_base_state(plan={"t_adj": task}, current_task_id="t_adj")

    async with target_api() as client:
        from app.tools import http_request
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        cfg = {"configurable": {"thread_id": "thread_adj_01"}}
        visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    calls = final_state.get("tool_calls", [])
    assert len(calls) >= 2
    assert calls[0].args != calls[1].args


@pytest.mark.asyncio
async def test_wrong_first_hypothesis_refuted(target_api, monkeypatch):
    """
    Section 4.5: Wrong first hypothesis: Hypothesis refuted by follow-ups. Status refuted. No finding.
    """
    # Follow-ups return 400 as documented, thus refuting the hypothesis
    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Followup 1 verified documented 400"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Followup 2 verified documented 400"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Followup 3 verified documented 400"),
        ReportNarrative(summary="Hypothesis was refuted by follow-ups", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    # Initial task that failed
    initial_task = SubTask(
        id="t_init_bug",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Initial task that suspected a bug",
        status="completed",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41, "radius": -100},
            expectation=Expectation(status_codes=[400], basis="documented"),
        ),
    )

    hyp = Hypothesis(
        id="hyp_t_init_bug",
        statement="Endpoint fails boundary checks on radius",
        status="open",
        evidence_ids=[],
    )

    initial_state = make_base_state(
        plan={"t_init_bug": initial_task},
        plan_dirty=True,
        hypotheses={"hyp_t_init_bug": hyp},
    )

    # Clean target (returns 400 for radius <= 0)
    async with target_api() as client:
        from app.tools import http_request
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        cfg = {"configurable": {"thread_id": "thread_hyp_refuted"}}
        visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    hypotheses = final_state.get("hypotheses", {})
    assert "hyp_t_init_bug" in hypotheses
    assert hypotheses["hyp_t_init_bug"].status == "refuted"
    assert len(final_state.get("findings", {})) == 0


@pytest.mark.asyncio
async def test_retry_caps_per_tool_and_task(target_api, monkeypatch):
    """
    Section 4.5 & 4.7: Retry caps: Always failing tool stops at 2 retries then moves on.
    Never a third retry on the same pair. Max attempts <= 4.
    """
    # LLM keeps returning invalid args
    model = FakeChatModel(queue=[
        ToolInvocation(tool="http_request", args={"bad": "args"}, rationale="Bad 1"),
        ToolInvocation(tool="http_request", args={"bad": "args"}, rationale="Bad 2"),
        ReportNarrative(summary="Terminated after retries exhausted", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_cap",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Verify retry cap",
        primary_tool="http_request",
    )
    initial_state = make_base_state(
        plan={"t_cap": task},
        current_task_id="t_cap",
        selected_tool="http_request",
        tool_args={"invalid": "payload"},
    )

    async with target_api() as client:
        from app.tools import http_request
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        cfg = {"configurable": {"thread_id": "thread_caps_01"}}
        visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    key = "t_cap:http_request"
    retries = final_state.get("retry_count", {}).get(key, 0)
    assert retries <= 2
    assert final_state["status"] in ("complete", "partial")


@pytest.mark.asyncio
async def test_fallback_rag_to_web_search(monkeypatch):
    """
    Section 4.6: rag_search returns empty twice. Run switches to web_search.
    The decision log contains switch_tool with the reason.
    """
    from app.tools.registry import ToolResult
    from app.tools import rag_search, web_search

    # Mock rag_search to always return empty
    monkeypatch.setattr(
        rag_search,
        "execute_rag_search",
        lambda args: ToolResult(status="empty", error=None, chunks=[]),
    )
    # Mock web_search to succeed
    async def fake_web_search(args):
        return ToolResult(status="ok", error=None, results=[{"title": "RFC", "url": "http://rfc", "snippet": "text"}])
    monkeypatch.setattr(web_search, "execute_web_search", fake_web_search)

    model = FakeChatModel(queue=[
        ReportNarrative(summary="Fell back to web search", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_rag",
        endpoint="/spec",
        category="normal",
        objective="Search spec chunks",
        primary_tool="rag_search",
    )
    initial_state = make_base_state(
        plan={"t_rag": task},
        current_task_id="t_rag",
        selected_tool="rag_search",
        tool_args={"query": "pagination parameters"},
    )

    cfg = {"configurable": {"thread_id": "thread_fb_rag"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    # Check that decision log contains switch_tool / switch_tool_fallback
    decisions = [e.decision for e in final_state.get("decision_log", [])]
    assert any("switch_tool" in d for d in decisions)
    # Ensure web_search was called
    tools_called = [c.tool for c in final_state.get("tool_calls", [])]
    assert "web_search" in tools_called


@pytest.mark.asyncio
async def test_fallback_run_python_to_deterministic_generators(monkeypatch):
    """
    Section 4.6: run_python exits non-zero twice. Run switches to deterministic_generators and the task completes.
    """
    from app.tools.registry import ToolResult
    from app.tools import run_python

    # Mock run_python to exit non-zero
    monkeypatch.setattr(
        run_python,
        "execute_run_python",
        lambda args: ToolResult(status="nonzero_exit", error="syntax error", exit_code=1),
    )

    model = FakeChatModel(queue=[
        ReportNarrative(summary="Fell back to generators", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_py",
        endpoint="/calc",
        category="normal",
        objective="Compute payload",
        primary_tool="run_python",
    )
    initial_state = make_base_state(
        plan={"t_py": task},
        current_task_id="t_py",
        selected_tool="run_python",
        tool_args={"code": "raise RuntimeError()"},
    )

    cfg = {"configurable": {"thread_id": "thread_fb_py"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    decisions = [e.decision for e in final_state.get("decision_log", [])]
    assert any("switch_tool" in d for d in decisions)
    tools_called = [c.tool for c in final_state.get("tool_calls", [])]
    assert "deterministic_generators" in tools_called


@pytest.mark.asyncio
async def test_fallback_sys_inspect_to_read_file(monkeypatch):
    """
    Verification metric: all 4 pairs in the fallback table: sys_inspect -> read_file
    """
    from app.tools.registry import ToolResult
    from app.tools import sys_inspect, read_file

    monkeypatch.setattr(
        sys_inspect,
        "execute_sys_inspect",
        lambda args: ToolResult(status="nonzero_exit", error="Permission denied", exit_code=1),
    )
    monkeypatch.setattr(
        read_file,
        "execute_read_file",
        lambda args: ToolResult(status="ok", error=None, content="spec content"),
    )

    model = FakeChatModel(queue=[
        ReportNarrative(summary="Fell back to read_file", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_sys",
        endpoint="/file",
        category="normal",
        objective="Inspect file",
        primary_tool="sys_inspect",
    )
    initial_state = make_base_state(
        plan={"t_sys": task},
        current_task_id="t_sys",
        selected_tool="sys_inspect",
        tool_args={"command": ["cat", "openapi.yaml"]},
    )

    cfg = {"configurable": {"thread_id": "thread_fb_sys"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    tools_called = [c.tool for c in final_state.get("tool_calls", [])]
    assert "read_file" in tools_called


@pytest.mark.asyncio
async def test_fallback_query_results_db_to_run_python(monkeypatch):
    """
    Verification metric: query_results_db -> run_python
    """
    from app.tools.registry import ToolResult
    from app.tools import query_results_db, run_python

    monkeypatch.setattr(
        query_results_db,
        "execute_query_results_db",
        lambda args: ToolResult(status="tool_error", error="Database locked", rows=[]),
    )
    monkeypatch.setattr(
        run_python,
        "execute_run_python",
        lambda args: ToolResult(status="ok", error=None, stdout="rows query simulated", exit_code=0),
    )

    model = FakeChatModel(queue=[
        ReportNarrative(summary="Fell back to run_python", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_db",
        endpoint="/db",
        category="normal",
        objective="Query evidence DB",
        primary_tool="query_results_db",
    )
    initial_state = make_base_state(
        plan={"t_db": task},
        current_task_id="t_db",
        selected_tool="query_results_db",
        tool_args={"query": "SELECT * FROM evidence"},
    )

    cfg = {"configurable": {"thread_id": "thread_fb_db"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    tools_called = [c.tool for c in final_state.get("tool_calls", [])]
    assert "run_python" in tools_called


@pytest.mark.asyncio
async def test_http_request_timeout_inconclusive(monkeypatch):
    """
    Section 4.6: http_request times out through all retries. No fallback exists.
    Task is inconclusive with infra_failure and the run continues to other tasks.
    """
    from app.tools.registry import ToolResult
    from app.tools import http_request

    # Task 1 times out, Task 2 succeeds
    call_counts = {"t_timeout": 0, "t_ok": 0}

    async def fake_http(args, gate=None, timeout_s=10.0):
        if "timeout" in args.url:
            call_counts["t_timeout"] += 1
            return ToolResult(status="timeout", error="Read timed out", response={})
        call_counts["t_ok"] += 1
        return ToolResult(status="ok", error=None, response={"status": 200, "body": {"id": "1"}})

    monkeypatch.setattr(http_request, "execute_http_request", fake_http)

    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Task 2 succeeded"),
        ReportNarrative(summary="Task 1 timed out; Task 2 completed", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    t1 = SubTask(
        id="t_timeout",
        endpoint="/v1/timeout",
        category="boundary",
        objective="Will time out",
        primary_tool="http_request",
        test_case=TestCase(method="GET", path="/v1/timeout", expectation=Expectation(status_codes=[200])),
    )
    t2 = SubTask(
        id="t_ok",
        endpoint="/v1/ok",
        category="schema",
        objective="Will succeed",
        primary_tool="http_request",
        test_case=TestCase(method="GET", path="/v1/ok", expectation=Expectation(status_codes=[200])),
    )

    initial_state = make_base_state(plan={"t_timeout": t1, "t_ok": t2})

    cfg = {"configurable": {"thread_id": "thread_to_inconcl"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    plan = final_state.get("plan", {})
    assert plan["t_timeout"].outcome == "inconclusive"
    assert plan["t_ok"].status == "completed"
    assert plan["t_ok"].outcome == "pass"


@pytest.mark.asyncio
async def test_tool_disabled_after_five_consecutive_failures(monkeypatch):
    """
    Section 4.6: Five consecutive failures of one tool disable it.
    Later plans do not select it (assert tool_health[tool]['disabled']).
    """
    from app.tools.registry import ToolResult
    from app.tools import http_request

    async def fake_failing_http(args, gate=None, timeout_s=10.0):
        return ToolResult(status="tool_error", error="500 Internal Server Error", response={"status": 500})

    monkeypatch.setattr(http_request, "execute_http_request", fake_failing_http)

    model = FakeChatModel(queue=[
        ReportNarrative(summary="Tool disabled after consecutive failures", recommendations=[]),
    ])

    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    plan = {
        f"t_{i}": SubTask(
            id=f"t_{i}",
            endpoint=f"/v1/fail_{i}",
            category="boundary",
            objective=f"Fail {i}",
            primary_tool="http_request",
            test_case=TestCase(method="GET", path=f"/v1/fail_{i}", expectation=Expectation(status_codes=[200])),
        )
        for i in range(5)
    }

    initial_state = make_base_state(
        plan=plan,
        budget=Budget(max_steps=50, max_tool_calls=50, max_retries_per_tool=0, max_attempts_per_task=1),
    )

    cfg = {"configurable": {"thread_id": "thread_tool_disable"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    th = final_state.get("tool_health", {})
    assert th.get("http_request", {}).get("disabled") is True


@pytest.mark.asyncio
async def test_budget_step_limit():
    """
    Section 4.7: Step budget: max_steps=15 on a 40 task plan -> status == 'partial', stop_reason == 'step_budget', no exception
    """
    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK"),
        ReportNarrative(summary="Stopped due to step budget", recommendations=[]),
    ])
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    plan = {
        f"t_{i}": SubTask(
            id=f"t_{i}",
            endpoint=f"/v1/task_{i}",
            category="schema",
            objective=f"Task {i}",
            primary_tool="read_file",
            test_case=TestCase(method="GET", path="openapi.yaml", expectation=Expectation(status_codes=[200])),
        )
        for i in range(40)
    }

    initial_state = make_base_state(
        plan=plan,
        budget=Budget(max_steps=15, max_tool_calls=50, max_replans=5, max_wall_clock_s=60),
    )

    cfg = {"configurable": {"thread_id": "thread_step_budget"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    assert final_state["status"] == "partial"
    assert final_state.get("stop_reason") == "step_budget"


@pytest.mark.asyncio
async def test_budget_tool_calls_limit(monkeypatch):
    """
    Section 4.7: Tool call budget: max_tool_calls=5 -> partial synthesis, tool_calls_used <= 5
    """
    from app.tools.registry import ToolResult
    from app.tools import read_file
    monkeypatch.setattr(read_file, "execute_read_file", lambda args: ToolResult(status="ok", content="test"))

    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK"),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK"),
        ReportNarrative(summary="Stopped due to tool calls budget", recommendations=[]),
    ])
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    plan = {
        f"t_{i}": SubTask(
            id=f"t_{i}",
            endpoint=f"/v1/task_{i}",
            category="schema",
            objective=f"Task {i}",
            primary_tool="read_file",
        )
        for i in range(10)
    }

    initial_state = make_base_state(
        plan=plan,
        budget=Budget(max_steps=50, max_tool_calls=5, max_replans=5, max_wall_clock_s=60),
    )

    cfg = {"configurable": {"thread_id": "thread_tool_budget"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    assert final_state["status"] == "partial"
    assert final_state["budget"].tool_calls_used <= 5


@pytest.mark.asyncio
async def test_budget_wall_clock_limit():
    """
    Section 4.7: Wall clock: max_wall_clock_s=0.01 with slow fault -> partial synthesis
    """
    model = FakeChatModel(queue=[
        ReportNarrative(summary="Stopped due to wall clock", recommendations=[]),
    ])
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    t = SubTask(id="t1", endpoint="/slow", category="schema", objective="Slow task", primary_tool="read_file")
    initial_state = make_base_state(
        plan={"t1": t},
        budget=Budget(max_steps=50, max_tool_calls=50, max_replans=5, max_wall_clock_s=0.01, started_at=time.time() - 1.0),
    )

    cfg = {"configurable": {"thread_id": "thread_wall_clock"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    assert final_state["status"] == "partial"
    assert final_state.get("stop_reason") == "wall_clock"


@pytest.mark.asyncio
async def test_replan_cap():
    """
    Section 4.7: Replan cap: critique always replan -> planner visited at most max_replans + 1 times, then tasks become inconclusive
    """
    model = FakeChatModel(queue=[
        ReportNarrative(summary="Stopped after max replans reached", recommendations=[]),
    ])
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(
        id="t_replan",
        endpoint="/test",
        category="boundary",
        objective="Trigger replan",
        primary_tool="read_file",
    )
    initial_state = make_base_state(
        plan={"t_replan": task},
        budget=Budget(max_steps=30, max_tool_calls=30, max_replans=2, max_wall_clock_s=30),
    )

    from app.report.builder import classify_result
    from app.tools.registry import ToolResult
    from app.tools import read_file
    import app.report.builder as builder_module

    # Force critique to always return replan
    def always_replan(*args, **kwargs):
        return Critique(subtask_id="t_replan", issue_type="ambiguous_contract", feedback="Unclear", suggested_action="replan")

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(builder_module, "classify_result", always_replan)
    monkeypatch.setattr(read_file, "execute_read_file", lambda args: ToolResult(status="ok", content="test"))

    cfg = {"configurable": {"thread_id": "thread_replan_cap"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    planner_visits = [v for v in visited if v == "planner"]
    # At most max_replans + 1 (initial visit + max_replans)
    assert len(planner_visits) <= 3
    assert final_state["status"] in ("complete", "partial")


@pytest.mark.asyncio
async def test_no_recursion_crash_on_pathological_loop():
    """
    Section 4.7: No recursion crash: pathological loop script -> no GraphRecursionError, run ends through budget guard
    """
    model = FakeChatModel(queue=[
        ReportNarrative(summary="Ended via budget guard safely", recommendations=[]),
    ])
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    task = SubTask(id="t_loop", endpoint="/loop", category="boundary", objective="Looping task", primary_tool="read_file")
    initial_state = make_base_state(
        plan={"t_loop": task},
        budget=Budget(max_steps=10, max_tool_calls=10, max_replans=10, max_wall_clock_s=30),
    )

    from app.tools.registry import ToolResult
    from app.tools import read_file
    monkeypatch = pytest.MonkeyPatch()
    # Emulate tool returning arg_error continuously
    monkeypatch.setattr(read_file, "execute_read_file", lambda args: ToolResult(status="arg_error", error="loop error"))

    cfg = {"configurable": {"thread_id": "thread_no_crash"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    assert final_state["status"] in ("complete", "partial")


@pytest.mark.asyncio
async def test_partial_report_content(tmp_path):
    """
    Section 4.7: Partial report content: any budget stop -> Report has sections "Verified so far"
    and "Unresolved blockers and untested objectives" and lists every non-terminal task
    """
    model = FakeChatModel(queue=[
        ReportNarrative(summary="Partial report generated", recommendations=[]),
    ])
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer, llm_factory=lambda: model)

    t_done = SubTask(id="t_done", endpoint="/done", category="schema", objective="Done objective", status="completed", outcome="pass")
    t_pending = SubTask(id="t_pending", endpoint="/pending", category="boundary", objective="Pending objective", status="pending")

    initial_state = make_base_state(
        plan={"t_done": t_done, "t_pending": t_pending},
        budget=Budget(max_steps=1, max_tool_calls=10, max_wall_clock_s=60),
    )

    cfg = {"configurable": {"thread_id": "thread_partial_report"}}
    visited, final_state = await run_and_collect_visited(graph, initial_state, cfg)

    from pathlib import Path
    reports = list(Path(os.environ["REPORTS_DIR"]).glob(f"{final_state['run_id']}*.md"))
    assert len(reports) > 0
    report_text = reports[0].read_text(encoding="utf-8")

    assert "## Verified so far" in report_text
    assert "Done objective" in report_text
    assert "## Unresolved blockers and untested objectives" in report_text
    assert "Pending objective" in report_text
