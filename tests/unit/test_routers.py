import pytest
import time
from typing import Any
from app.agent.state import (
    AgentState,
    Budget,
    SubTask,
    ExecResult,
    ValidationResult,
    Critique,
    MetaAction,
    RouteDecision,
)
from app.agent.routers import (
    decide_after_planner,
    decide_after_executor,
    decide_after_validator,
    decide_after_meta,
)


def make_state(**overrides: Any) -> AgentState:
    now = time.time()
    base_state: AgentState = {
        "run_id": "r_001",
        "base_url": "http://testserver",
        "budget": Budget(
            max_steps=60,
            max_tool_calls=80,
            max_replans=5,
            max_wall_clock_s=600,
            max_retries_per_tool=2,
            max_attempts_per_task=4,
            steps_used=0,
            tool_calls_used=0,
            replans_used=0,
            started_at=now,
        ),
        "plan": {},
        "current_task_id": None,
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
        "pending_meta": None,
        "meta_result": None,
        "clarifications": [],
        "decision_log": [],
        "status": "running",
        "stop_reason": None,
        "plan_dirty": False,
    }
    base_state.update(overrides)
    return base_state


# 19+ test cases covering each table row in testing_guide.md section 3.4
ROUTER_CASES = [
    # --- Planner ---
    (
        "planner_budget_exhausted",
        decide_after_planner,
        lambda: make_state(budget=Budget(max_steps=10, max_tool_calls=10, max_replans=5, max_wall_clock_s=60, steps_used=10)),
        "synthesizer",
    ),
    (
        "planner_pending_meta",
        decide_after_planner,
        lambda: make_state(pending_meta=MetaAction(name="request_clarification", args={"question": "q"})),
        "meta_tool_handler",
    ),
    (
        "planner_no_pending_tasks",
        decide_after_planner,
        lambda: make_state(plan={"t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, status="completed")}),
        "synthesizer",
    ),
    (
        "planner_has_pending_task",
        decide_after_planner,
        lambda: make_state(plan={"t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, status="pending")}),
        "executor",
    ),

    # --- Executor ---
    (
        "executor_budget_exhausted",
        decide_after_executor,
        lambda: make_state(budget=Budget(max_steps=10, max_tool_calls=10, max_replans=5, max_wall_clock_s=60, steps_used=10)),
        "synthesizer",
    ),
    (
        "executor_arg_error_can_retry",
        decide_after_executor,
        lambda: make_state(
            current_task_id="t1",
            selected_tool="http_request",
            last_exec=ExecResult(call_id="c1", tool="http_request", status="arg_error", error="bad radius"),
            retry_count={"t1:http_request": 0},
        ),
        "executor",
    ),
    (
        "executor_arg_error_retries_exhausted_with_fallback",
        decide_after_executor,
        lambda: make_state(
            current_task_id="t1",
            selected_tool="rag_search",
            last_exec=ExecResult(call_id="c1", tool="rag_search", status="arg_error", error="bad query"),
            retry_count={"t1:rag_search": 2},
        ),
        "meta_tool_handler",
    ),
    (
        "executor_timeout_retries_exhausted_no_fallback",
        decide_after_executor,
        lambda: make_state(
            current_task_id="t1",
            selected_tool="http_request",
            last_exec=ExecResult(call_id="c1", tool="http_request", status="timeout", error="timed out"),
            retry_count={"t1:http_request": 2},
        ),
        "validator",
    ),
    (
        "executor_blocked",
        decide_after_executor,
        lambda: make_state(
            current_task_id="t1",
            selected_tool="http_request",
            last_exec=ExecResult(call_id="c1", tool="http_request", status="blocked", error="safety block"),
        ),
        "validator",
    ),
    (
        "executor_ok_to_validator",
        decide_after_executor,
        lambda: make_state(
            current_task_id="t1",
            selected_tool="http_request",
            last_exec=ExecResult(call_id="c1", tool="http_request", status="ok"),
        ),
        "validator",
    ),

    # --- Validator ---
    (
        "validator_budget_exhausted",
        decide_after_validator,
        lambda: make_state(budget=Budget(max_steps=10, max_tool_calls=10, max_replans=5, max_wall_clock_s=60, steps_used=10)),
        "synthesizer",
    ),
    (
        "validator_valid_tasks_remain",
        decide_after_validator,
        lambda: make_state(
            current_task_id="t1",
            plan={
                "t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, status="completed", outcome="pass"),
                "t2": SubTask(id="t2", endpoint="GET /v2", category="normal", objective="o", priority=2, status="pending"),
            },
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="ok", feedback="", suggested_action="accept"),
            ),
        ),
        "executor",
    ),
    (
        "validator_adjust_args_can_retry",
        decide_after_validator,
        lambda: make_state(
            current_task_id="t1",
            selected_tool="http_request",
            plan={"t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, attempts=1)},
            retry_count={"t1:http_request": 1},
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="api_defect", feedback="adjust param", suggested_action="adjust_args"),
            ),
        ),
        "executor",
    ),
    (
        "validator_adjust_args_retries_exhausted",
        decide_after_validator,
        lambda: make_state(
            current_task_id="t1",
            selected_tool="http_request",
            plan={"t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, attempts=1)},
            retry_count={"t1:http_request": 2},
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="api_defect", feedback="adjust param", suggested_action="adjust_args"),
            ),
        ),
        # retries exhausted -> cannot go to executor
        "synthesizer",  # or non-executor (e.g. planner or next task / synthesizer)
    ),
    (
        "validator_switch_tool",
        decide_after_validator,
        lambda: make_state(
            current_task_id="t1",
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="infra_failure", feedback="", suggested_action="switch_tool"),
            ),
        ),
        "meta_tool_handler",
    ),
    (
        "validator_clarify",
        decide_after_validator,
        lambda: make_state(
            current_task_id="t1",
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="ambiguous_contract", feedback="", suggested_action="clarify"),
            ),
        ),
        "meta_tool_handler",
    ),
    (
        "validator_replan_under_limit",
        decide_after_validator,
        lambda: make_state(
            budget=Budget(max_steps=60, max_tool_calls=80, max_replans=5, max_wall_clock_s=600, replans_used=2),
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="api_defect", feedback="", suggested_action="replan"),
            ),
        ),
        "planner",
    ),
    (
        "validator_replan_limit_reached",
        decide_after_validator,
        lambda: make_state(
            budget=Budget(max_steps=60, max_tool_calls=80, max_replans=5, max_wall_clock_s=600, replans_used=5),
            plan={"t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, status="in_progress")},
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="api_defect", feedback="", suggested_action="replan"),
            ),
        ),
        "synthesizer",  # replans exhausted and no other runnable tasks -> synthesizer
    ),
    (
        "validator_valid_no_tasks_remain",
        decide_after_validator,
        lambda: make_state(
            current_task_id="t1",
            plan={"t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, status="completed", outcome="pass")},
            validation=ValidationResult(
                subtask_id="t1",
                deterministic=[],
                critique=Critique(subtask_id="t1", issue_type="ok", feedback="", suggested_action="accept"),
            ),
        ),
        "synthesizer",
    ),

    # --- Meta ---
    (
        "meta_budget_exhausted",
        decide_after_meta,
        lambda: make_state(budget=Budget(max_steps=10, max_tool_calls=10, max_replans=5, max_wall_clock_s=60, steps_used=10)),
        "synthesizer",
    ),
    (
        "meta_select_tool_to_executor",
        decide_after_meta,
        lambda: make_state(meta_result={"next_node": "executor"}),
        "executor",
    ),
    (
        "meta_update_plan_runnable_to_executor",
        decide_after_meta,
        lambda: make_state(
            meta_result={"next_node": "executor"},
            plan={"t1": SubTask(id="t1", endpoint="GET /v1", category="normal", objective="o", priority=1, status="pending")},
        ),
        "executor",
    ),
    (
        "meta_default_to_planner",
        decide_after_meta,
        lambda: make_state(meta_result=None),
        "planner",
    ),
]


@pytest.mark.unit
@pytest.mark.parametrize("name,decider,state_factory,expected_node", ROUTER_CASES)
def test_routing_table_rows(name, decider, state_factory, expected_node):
    state = state_factory()
    decision = decider(state)
    assert isinstance(decision, RouteDecision)
    assert decision.next_node == expected_node, f"[{name}] expected {expected_node}, got {decision.next_node}"
    assert decision.reason, f"[{name}] reason must be non-empty"
    assert len(decision.reason) <= 300, f"[{name}] reason cannot exceed 300 chars"
