from __future__ import annotations
from app.agent.nodes.validator import make_validator
from app.agent.state import (
    Budget,
    Evidence,
    ExecResult,
    Expectation,
    Finding,
    Hypothesis,
    SubTask,
    TestCase as ApiTestCase,
)


def _no_llm():
    raise RuntimeError("no LLM in this test")


async def test_passing_follow_up_refutes_hypothesis_with_existing_finding(tmp_path):
    """The passing check produces no finding of its own, but an earlier one exists."""
    task = SubTask(
        id="followup_1",
        endpoint="GET /v1/items",
        category="boundary",
        objective="Follow-up check",
        parent_id="h1",
        status="in_progress",
        test_case=ApiTestCase(
            method="GET",
            path="/v1/items",
            expectation=Expectation(status_codes=[200], basis="documented"),
        ),
    )
    state = {
        "run_id": "run_refute",
        "config": {"db_path": str(tmp_path / "app.sqlite")},
        "budget": Budget(),
        "plan": {task.id: task},
        "current_task_id": task.id,
        "selected_tool": "http_request",
        "last_exec": ExecResult(call_id="c1", tool="http_request", status="ok", evidence_id="e1"),
        "tool_evidence": {
            "e1": Evidence(
                evidence_id="e1",
                subtask_id=task.id,
                request={"method": "GET", "url": "http://testserver/v1/items", "query": {}},
                response={
                    "status": 200,
                    "body": {"items": [1]},
                    "headers": {"content-type": "application/json"},
                },
            )
        },
        "findings": {
            "f0": Finding(
                id="f0",
                classification="contract_violation",
                status="suspected",
                severity="low",
                endpoint="/v1/items",
                expected="400",
                actual="200",
                expectation_basis="documented",
                evidence_ids=["e0"],
                repro=[],
            )
        },
        "hypotheses": {
            "h1": Hypothesis(id="h1", statement="s", status="open", follow_up_task_ids=[task.id])
        },
    }

    result = await make_validator(_no_llm)(state)

    assert result["hypotheses"]["h1"].status == "refuted"
