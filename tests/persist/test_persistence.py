from __future__ import annotations
import os
import uuid
import pytest
from typing import Any, Dict, List
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from app.agent.graph import build_graph
from app.agent.state import (
    AgentState,
    Budget,
    CheckResult,
    Claim,
    Critique,
    Evidence,
    ExecResult,
    Finding,
    MetaAction,
    SubTask,
    TestCase,
    Expectation,
    ToolCallRecord,
    ValidationResult,
)
from app.agent.nodes.planner import PlannerOutput
from app.agent.nodes.executor import ToolInvocation
from app.agent.nodes.synthesizer import ReportNarrative
from app.validation.semantic import SemanticVerdict
from tests.conftest import FakeChatModel
from app.tools import http_request
from app import db


def make_test_state(plan=None, budget=None, config=None, **kwargs) -> AgentState:
    b = budget or Budget(
        max_steps=20,
        max_tool_calls=20,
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
        "run_id": kwargs.get("run_id", f"run_{uuid.uuid4().hex[:6]}"),
        "base_url": c["base_url"],
        "config": c,
        "spec": {},
        "plan": plan or {},
        "plan_dirty": False,
        "current_task_id": next(iter(plan.keys())) if plan else None,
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
async def test_checkpoint_written(tmp_path, target_api, monkeypatch):
    """
    Section 6: Checkpoint written: Run to completion with thread_id=r1.
    aget_state returns final values including decision_log.
    """
    db_file = str(tmp_path / "app.sqlite")
    ckpt_file = str(tmp_path / "checkpoints.sqlite")
    db.init_db(db_file)

    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Healthy"),
        ReportNarrative(summary="Execution finished cleanly", recommendations=[]),
    ])

    task = SubTask(
        id="t1",
        endpoint="/v1/restaurants/nearby",
        category="normal",
        objective="Check service nearby",
        primary_tool="http_request",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    run_id = "run_chk_01"
    initial_state = make_test_state(
        plan={"t1": task},
        run_id=run_id,
        config={
            "base_url": "http://testserver",
            "db_path": db_file,
            "interactive": False,
            "max_steps": 20,
            "max_tool_calls": 20,
            "max_retries_per_tool": 2,
            "max_attempts_per_task": 4,
            "max_replans": 3,
            "max_wall_clock_s": 30,
        },
    )

    async with target_api() as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver:
            graph = build_graph(checkpointer=saver, llm_factory=lambda: model)
            config = {"configurable": {"thread_id": "r1"}}

            async for _ in graph.astream(initial_state, config=config, stream_mode="updates"):
                pass

            snapshot = await graph.aget_state(config)

    assert snapshot is not None
    assert snapshot.values["status"] == "complete"
    assert len(snapshot.values["decision_log"]) > 0
    assert snapshot.values["run_id"] == run_id

    # Verify db records
    saved_run = db.get_run(run_id, db_path=db_file)
    assert saved_run is not None
    assert saved_run["status"] == "complete"

    decisions = db.get_decisions(run_id, db_path=db_file)
    assert len(decisions) > 0

    evs = db.get_evidence(run_id, db_path=db_file)
    assert len(evs) > 0

    rep = db.get_report(run_id, db_path=db_file)
    assert rep is not None


@pytest.mark.asyncio
async def test_restart_recovery(tmp_path, target_api, monkeypatch):
    """
    Section 6: Restart recovery: Run with a script that raises after the third node.
    Rebuild graph and saver from the same SQLite file. Resume the thread.
    Run continues from the checkpoint. Completed tasks are not re-executed (compare tool_calls count).
    """
    db_file = str(tmp_path / "app.sqlite")
    ckpt_file = str(tmp_path / "checkpoints.sqlite")
    db.init_db(db_file)

    task1 = SubTask(
        id="t1",
        endpoint="/v1/restaurants/nearby",
        category="normal",
        objective="Task 1",
        primary_tool="http_request",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    task2 = SubTask(
        id="t2",
        endpoint="/v1/restaurants/nearby",
        category="normal",
        objective="Task 2",
        primary_tool="http_request",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.78, "lng": -122.42},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    run_id = "run_restart_01"
    initial_state = make_test_state(
        plan={"t1": task1, "t2": task2},
        run_id=run_id,
        config={
            "base_url": "http://testserver",
            "db_path": db_file,
            "interactive": False,
            "max_steps": 20,
            "max_tool_calls": 20,
            "max_retries_per_tool": 2,
            "max_attempts_per_task": 4,
            "max_replans": 3,
            "max_wall_clock_s": 30,
        },
    )

    class CrashDuringTask2Model:
        def __init__(self):
            self.calls = 0

        def with_structured_output(self, schema):
            parent = self
            class R:
                async def ainvoke(self, *a, **kw):
                    parent.calls += 1
                    if parent.calls == 1:
                        return SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK 1")
                    raise RuntimeError("Simulated process crash after third node")
            return R()

    config = {"configurable": {"thread_id": "r_recover"}}

    async with target_api() as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        # First run: task 1 completes, then raises during task 2
        try:
            async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver1:
                graph1 = build_graph(checkpointer=saver1, llm_factory=lambda: CrashDuringTask2Model())
                await graph1.ainvoke(initial_state, config=config)
        except RuntimeError:
            pass

        # Verify task 1 completed in checkpoint
        async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver_check:
            g_check = build_graph(checkpointer=saver_check, llm_factory=lambda: CrashDuringTask2Model())
            snap_mid = await g_check.aget_state(config)
            assert snap_mid.values["plan"]["t1"].status == "completed"

        # Second run: rebuild graph and saver from the same SQLite file and resume the thread
        model2 = FakeChatModel(queue=[
            SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK 2"),
            ReportNarrative(summary="All tasks complete after recovery", recommendations=[]),
        ])

        async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver2:
            graph2 = build_graph(checkpointer=saver2, llm_factory=lambda: model2)
            async for _ in graph2.astream(None, config=config, stream_mode="updates"):
                pass

            final_snap = await graph2.aget_state(config)

    assert final_snap.values["status"] == "complete"
    # Completed task 1 was NOT re-executed: exactly 2 tool calls total (1 for t1, 1 for t2)
    assert len(final_snap.values["tool_calls"]) == 2
    assert final_snap.values["plan"]["t1"].status == "completed"
    assert final_snap.values["plan"]["t2"].status == "completed"


@pytest.mark.asyncio
async def test_interrupt_pause(tmp_path):
    """
    Section 6: Interrupt pause: Interactive run reaches request_clarification.
    snapshot.next non-empty, interrupt payload contains the question, status == 'awaiting_input'.
    """
    ckpt_file = str(tmp_path / "checkpoints.sqlite")
    model = FakeChatModel(queue=[
        ReportNarrative(summary="Summary", recommendations=[]),
    ])

    task = SubTask(
        id="t_clarify",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Validate radius",
        primary_tool="http_request",
    )
    clarify_action = MetaAction(
        name="request_clarification",
        args={"question": "Should negative radius return 400 or 422?", "options": ["400", "422"]},
    )
    initial_state = make_test_state(
        plan={"t_clarify": task},
        pending_meta=clarify_action,
        config={
            "interactive": True,
            "base_url": "http://testserver",
            "max_steps": 20,
            "max_tool_calls": 20,
            "max_retries_per_tool": 2,
            "max_attempts_per_task": 4,
            "max_replans": 3,
            "max_wall_clock_s": 30,
        },
    )

    config = {"configurable": {"thread_id": "r_pause"}}

    async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver:
        graph = build_graph(checkpointer=saver, llm_factory=lambda: model)

        # Run until interrupt
        async for _ in graph.astream(initial_state, config=config, stream_mode="updates"):
            pass

        snapshot = await graph.aget_state(config)

    assert bool(snapshot.next) is True
    assert "meta_tool_handler" in snapshot.next
    assert len(snapshot.tasks) > 0
    assert len(snapshot.tasks[0].interrupts) > 0
    interrupt_payload = snapshot.tasks[0].interrupts[0].value
    assert interrupt_payload["question"] == "Should negative radius return 400 or 422?"
    assert interrupt_payload["options"] == ["400", "422"]
    assert snapshot.values["status"] == "awaiting_input"


@pytest.mark.asyncio
async def test_resume(tmp_path, target_api, monkeypatch):
    """
    Section 6: Resume: Command(resume='treat negative radius as invalid').
    Answer appears in clarifications. Next route is planner. Run completes.
    """
    ckpt_file = str(tmp_path / "checkpoints.sqlite")
    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified"),
        ReportNarrative(summary="Completed after resume", recommendations=[]),
    ])

    task = SubTask(
        id="t_clarify",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Validate radius",
        primary_tool="http_request",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    clarify_action = MetaAction(
        name="request_clarification",
        args={"question": "How to handle negative radius?", "options": []},
    )
    initial_state = make_test_state(
        plan={"t_clarify": task},
        pending_meta=clarify_action,
        config={
            "interactive": True,
            "base_url": "http://testserver",
            "max_steps": 20,
            "max_tool_calls": 20,
            "max_retries_per_tool": 2,
            "max_attempts_per_task": 4,
            "max_replans": 3,
            "max_wall_clock_s": 30,
        },
    )

    config = {"configurable": {"thread_id": "r_resume"}}

    async with target_api() as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver:
            graph = build_graph(checkpointer=saver, llm_factory=lambda: model)

            # 1. Run until pause
            async for _ in graph.astream(initial_state, config=config, stream_mode="updates"):
                pass

            # 2. Resume with Command(resume=...)
            resume_cmd = Command(resume="treat negative radius as invalid")
            async for _ in graph.astream(resume_cmd, config=config, stream_mode="updates"):
                pass

            final_snapshot = await graph.aget_state(config)

    assert final_snapshot.values["status"] == "complete"
    clarifications = final_snapshot.values.get("clarifications", [])
    assert any(c.get("answer") == "treat negative radius as invalid" for c in clarifications)
    decisions = [d.decision for d in final_snapshot.values.get("decision_log", [])]
    assert "handle_meta_action" in decisions or any("clarification" in str(d).lower() for d in decisions)


@pytest.mark.asyncio
async def test_process_restart_during_pause(tmp_path, target_api, monkeypatch):
    """
    Section 6: Process restart during pause: Pause, discard graph objects, rebuild from SQLite, resume.
    Same result as resume.
    """
    ckpt_file = str(tmp_path / "checkpoints.sqlite")

    model1 = FakeChatModel(queue=[])
    task = SubTask(
        id="t_pause_restart",
        endpoint="/v1/restaurants/nearby",
        category="boundary",
        objective="Validate radius",
        primary_tool="http_request",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    initial_state = make_test_state(
        plan={"t_pause_restart": task},
        pending_meta=MetaAction(name="request_clarification", args={"question": "Clarify?", "options": ["A", "B"]}),
        config={"interactive": True, "base_url": "http://testserver", "max_steps": 20, "max_tool_calls": 20, "max_retries_per_tool": 2, "max_attempts_per_task": 4, "max_replans": 3, "max_wall_clock_s": 30},
    )

    config = {"configurable": {"thread_id": "r_restart_during_pause"}}

    # 1. Run until paused
    async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver1:
        graph1 = build_graph(checkpointer=saver1, llm_factory=lambda: model1)
        async for _ in graph1.astream(initial_state, config=config, stream_mode="updates"):
            pass

    # Discard graph1 and saver1 completely
    del graph1
    del saver1

    # 2. Rebuild from SQLite and resume
    model2 = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified"),
        ReportNarrative(summary="Restart resume summary", recommendations=[]),
    ])

    async with target_api() as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver2:
            graph2 = build_graph(checkpointer=saver2, llm_factory=lambda: model2)
            async for _ in graph2.astream(Command(resume="Answer A"), config=config, stream_mode="updates"):
                pass

            snapshot = await graph2.aget_state(config)

    assert snapshot.values["status"] == "complete"
    assert any(c.get("answer") == "Answer A" for c in snapshot.values.get("clarifications", []))


@pytest.mark.asyncio
async def test_thread_isolation(tmp_path, target_api, monkeypatch):
    """
    Section 6: Thread isolation: Two runs with different thread_id. State never leaks between threads.
    """
    ckpt_file = str(tmp_path / "checkpoints.sqlite")

    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK1"),
        ReportNarrative(summary="T1 complete", recommendations=[]),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="OK2"),
        ReportNarrative(summary="T2 complete", recommendations=[]),
    ])

    taskA = SubTask(
        id="task_A",
        endpoint="/v1/restaurants/nearby",
        category="normal",
        objective="Task A",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.77, "lng": -122.41},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    taskB = SubTask(
        id="task_B",
        endpoint="/v1/restaurants/nearby",
        category="normal",
        objective="Task B",
        test_case=TestCase(
            method="GET",
            path="/v1/restaurants/nearby",
            query={"lat": 37.78, "lng": -122.42},
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )

    stateA = make_test_state(plan={"task_A": taskA}, run_id="run_A")
    stateB = make_test_state(plan={"task_B": taskB}, run_id="run_B")

    cfgA = {"configurable": {"thread_id": "thread_A"}}
    cfgB = {"configurable": {"thread_id": "thread_B"}}

    async with target_api() as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)

        async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver:
            graph = build_graph(checkpointer=saver, llm_factory=lambda: model)

            # Run thread A
            async for _ in graph.astream(stateA, config=cfgA, stream_mode="updates"):
                pass

            # Run thread B
            async for _ in graph.astream(stateB, config=cfgB, stream_mode="updates"):
                pass

            snapA = await graph.aget_state(cfgA)
            snapB = await graph.aget_state(cfgB)

    # State in A has task_A and not task_B
    assert "task_A" in snapA.values["plan"]
    assert "task_B" not in snapA.values["plan"]
    assert snapA.values["run_id"] == "run_A"

    # State in B has task_B and not task_A
    assert "task_B" in snapB.values["plan"]
    assert "task_A" not in snapB.values["plan"]
    assert snapB.values["run_id"] == "run_B"


@pytest.mark.asyncio
async def test_side_effects_before_interrupt(tmp_path, monkeypatch):
    """
    Section 6: Side effects before interrupt: Count HTTP calls made by the meta node before the interrupt: Zero.
    """
    ckpt_file = str(tmp_path / "checkpoints.sqlite")
    http_calls = []
    original_exec = http_request.execute_http_request

    def mock_exec(*args, **kwargs):
        http_calls.append(args)
        return original_exec(*args, **kwargs)

    monkeypatch.setattr(http_request, "execute_http_request", mock_exec)

    task = SubTask(id="t_side_effect", endpoint="/v1/clarify", category="boundary", objective="Clarify test")
    initial_state = make_test_state(
        plan={"t_side_effect": task},
        pending_meta=MetaAction(name="request_clarification", args={"question": "Any question?", "options": []}),
        config={"interactive": True, "base_url": "http://testserver", "max_steps": 20, "max_tool_calls": 20, "max_retries_per_tool": 2, "max_attempts_per_task": 4, "max_replans": 3, "max_wall_clock_s": 30},
    )

    config = {"configurable": {"thread_id": "r_side_effects"}}

    async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver:
        graph = build_graph(checkpointer=saver, llm_factory=lambda: FakeChatModel([]))
        async for _ in graph.astream(initial_state, config=config, stream_mode="updates"):
            pass

    assert len(http_calls) == 0


@pytest.mark.asyncio
async def test_non_interactive_clarification_inconclusive(tmp_path):
    """
    Non-interactive run: marks task inconclusive and logs reason without pausing.
    """
    ckpt_file = str(tmp_path / "checkpoints.sqlite")
    task = SubTask(
        id="t_non_interactive",
        endpoint="/v1/clarify",
        category="boundary",
        objective="Validate non-interactive clarification",
    )
    initial_state = make_test_state(
        plan={"t_non_interactive": task},
        pending_meta=MetaAction(name="request_clarification", args={"question": "Unclear spec", "options": []}),
        config={"interactive": False, "base_url": "http://testserver", "max_steps": 20, "max_tool_calls": 20, "max_retries_per_tool": 2, "max_attempts_per_task": 4, "max_replans": 3, "max_wall_clock_s": 30},
    )

    model = FakeChatModel(queue=[
        ReportNarrative(summary="Non-interactive ended", recommendations=[]),
    ])

    config = {"configurable": {"thread_id": "r_non_interactive"}}

    async with AsyncSqliteSaver.from_conn_string(ckpt_file) as saver:
        graph = build_graph(checkpointer=saver, llm_factory=lambda: model)
        async for _ in graph.astream(initial_state, config=config, stream_mode="updates"):
            pass

        snap = await graph.aget_state(config)

    assert snap.values["status"] in ("complete", "partial")
    t = snap.values["plan"]["t_non_interactive"]
    assert t.status == "completed"
    assert t.outcome == "inconclusive"


@pytest.mark.asyncio
async def test_db_crud(tmp_path):
    """
    Test app/db.py tables and CRUD functions.
    """
    db_file = str(tmp_path / "app.sqlite")
    db.init_db(db_file)

    # 1. Run
    db.save_run(
        run_id="r_test",
        status="running",
        created_at=1234567.89,
        config_json='{"base_url": "http://testserver"}',
        stop_reason=None,
        db_path=db_file,
    )
    r = db.get_run("r_test", db_path=db_file)
    assert r is not None
    assert r["id"] == "r_test"
    assert r["status"] == "running"

    db.save_run(
        run_id="r_test",
        status="complete",
        created_at=1234567.89,
        config_json='{"base_url": "http://testserver"}',
        stop_reason=None,
        db_path=db_file,
    )
    r2 = db.get_run("r_test", db_path=db_file)
    assert r2["status"] == "complete"

    # 2. Decision
    db.save_decision(
        run_id="r_test",
        step=1,
        node="planner",
        decision="execute_task",
        reason="First task ready",
        next_node="executor",
        ts=1234568.0,
        db_path=db_file,
    )
    decs = db.get_decisions("r_test", db_path=db_file)
    assert len(decs) == 1
    assert decs[0]["node"] == "planner"
    assert decs[0]["decision"] == "execute_task"

    # 3. Evidence
    db.save_evidence(
        run_id="r_test",
        evidence_id="e_001",
        call_id="c_001",
        subtask_id="t1",
        request_json='{"method": "GET"}',
        response_json='{"status": 200}',
        db_path=db_file,
    )
    evs = db.get_evidence("r_test", db_path=db_file)
    assert len(evs) == 1
    assert evs[0]["evidence_id"] == "e_001"

    # 4. Finding
    db.save_finding(
        run_id="r_test",
        finding_id="f_001",
        status="confirmed",
        finding_json='{"classification": "contract_violation"}',
        db_path=db_file,
    )
    fnds = db.get_findings("r_test", db_path=db_file)
    assert len(fnds) == 1
    assert fnds[0]["id"] == "f_001"
    assert fnds[0]["status"] == "confirmed"

    # 5. Report
    db.save_report(
        run_id="r_test",
        markdown="# Report",
        report_json='{"summary": "Test Report"}',
        db_path=db_file,
    )
    rep = db.get_report("r_test", db_path=db_file)
    assert rep is not None
    assert rep["markdown"] == "# Report"
