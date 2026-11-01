import pytest
from app.agent.state import (
    merge_by_key,
    SubTask,
    Expectation,
    TestCase,
    Budget,
    AgentState,
)


@pytest.mark.unit
def test_merge_by_key():
    left = {"a": 1, "b": 2}
    right = {"b": 20, "c": 30}
    merged = merge_by_key(left, right)
    assert merged == {"a": 1, "b": 20, "c": 30}

    # Handling empty / None dicts
    assert merge_by_key({}, {"a": 1}) == {"a": 1}
    assert merge_by_key({"a": 1}, {}) == {"a": 1}


@pytest.mark.unit
def test_subtask_transitions():
    exp = Expectation(
        status_codes=[200],
        basis="documented",
        source_ref="openapi#/paths/~1v1~1restaurants~1nearby/get/responses/200",
    )
    tc = TestCase(
        method="GET",
        path="/v1/restaurants/nearby",
        query={"lat": 37.77, "lng": -122.41},
        expectation=exp,
    )
    task = SubTask(
        id="t_001",
        endpoint="GET /v1/restaurants/nearby",
        category="normal",
        objective="Verify nearby restaurants normal case",
        priority=1,
        test_case=tc,
    )
    assert task.status == "pending"
    assert task.outcome == "unknown"

    # Transition to in_progress
    task.status = "in_progress"
    assert task.status == "in_progress"

    # Transition to completed / pass
    task.status = "completed"
    task.outcome = "pass"
    assert task.status == "completed"
    assert task.outcome == "pass"

    # Transition to failed / defect
    task.status = "failed"
    task.outcome = "defect"
    assert task.status == "failed"
    assert task.outcome == "defect"
