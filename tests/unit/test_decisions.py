import pytest
from pydantic import ValidationError
from app.agent.state import RouteDecision, DecisionLogEntry


@pytest.mark.unit
def test_route_decision_valid():
    rd = RouteDecision(
        decision="retry_with_adjusted_args",
        reason="Query parameter radius must be a positive integer per OpenAPI contract.",
        next_node="executor",
    )
    assert rd.decision == "retry_with_adjusted_args"
    assert rd.next_node == "executor"
    assert len(rd.reason) <= 300


@pytest.mark.unit
def test_route_decision_rejects_invalid_next_node():
    with pytest.raises(ValidationError):
        RouteDecision(
            decision="test_decision",
            reason="valid reason",
            next_node="invalid_node_name",  # type: ignore
        )


@pytest.mark.unit
def test_route_decision_rejects_long_reason():
    long_reason = "x" * 301
    with pytest.raises(ValidationError):
        RouteDecision(
            decision="test_decision",
            reason=long_reason,
            next_node="executor",
        )


@pytest.mark.unit
def test_decision_log_entry():
    entry = DecisionLogEntry(
        step=1,
        node="planner",
        subtask_id="t_001",
        decision="activate_first_task",
        reason="Plan initialized and first task selected",
        next_node="executor",
        ts=1234567890.0,
    )
    assert entry.step == 1
    assert entry.node == "planner"
    assert entry.next_node == "executor"


@pytest.mark.unit
def test_log_decision_function():
    from app.agent.decisions import log_decision
    from app.agent.state import Budget

    state = {
        "budget": Budget(max_steps=10, max_tool_calls=10, max_replans=5, max_wall_clock_s=60, steps_used=3),
        "current_task_id": "t_042",
        "decision_log": [],
    }

    def dummy_decider(s):
        return RouteDecision(
            decision="proceed_to_executor",
            reason="Runnable task available",
            next_node="executor",
        )

    entry = log_decision(state, "planner", dummy_decider)
    assert entry.step == 3
    assert entry.node == "planner"
    assert entry.subtask_id == "t_042"
    assert entry.decision == "proceed_to_executor"
    assert entry.next_node == "executor"

