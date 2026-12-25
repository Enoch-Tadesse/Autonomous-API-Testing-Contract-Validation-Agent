from __future__ import annotations
import pytest

from app.agent.invocation import build_tool_args, curl_command
from app.agent.planning import follow_up_tasks, postman_tasks, skip_untestable
from app.agent.state import ExecResult, Expectation, SubTask, TestCase as ApiTestCase
from app.report.builder import classify_result
from app.spec.parser import parse_openapi
from app.tools.generators import generate_subtasks
from app.validation.checks import check_non_empty, check_service_available, check_status_code

SPEC = {
    "openapi": "3.0.3",
    "paths": {
        "/orders/{order_id}": {
            "parameters": [{"name": "order_id", "in": "path", "required": True, "example": "o-1",
                            "schema": {"type": "string"}}],
            "get": {
                "security": [{"Bearer": []}],
                "parameters": [{"name": "depth", "in": "query",
                                "schema": {"type": "integer", "minimum": 3, "maximum": 9}}],
                "responses": {"200": {"description": "ok"}, "400": {"description": "bad"}, "401": {"description": "no"}},
            },
            "put": {
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object", "required": ["note"], "properties": {"note": {"type": "string"}}}}}},
                "responses": {"200": {"description": "ok"}},
            },
        }
    },
}


@pytest.fixture
def endpoints():
    return parse_openapi(SPEC)


def boundary_task(endpoints, value):
    return next(t for t in generate_subtasks(endpoints)
                if t.test_case.mutated_field == "depth" and t.test_case.mutated_value == value)


def test_generated_requests_use_path_example_token_and_body(endpoints):
    tasks = generate_subtasks(endpoints, auth_token="secret")
    assert all(t.test_case.path == "/orders/o-1" for t in tasks)
    boundary = [t for t in tasks if t.category == "boundary"]
    assert boundary and all(t.test_case.headers == {"Authorization": "Bearer secret"} for t in boundary)
    put = next(t for t in tasks if t.test_case.method == "PUT")
    assert put.test_case.body == {"note": "sample_value"}


@pytest.mark.parametrize("value,expected", [(2, [2, 1, 10]), (10, [10, 11, 2]), (3, [3, 4]), (9, [9, 8])])
def test_follow_ups_come_from_the_documented_bounds(endpoints, value, expected):
    tasks = follow_up_tasks("hyp_x", boundary_task(endpoints, value), endpoints)
    assert [t.test_case.query["depth"] for t in tasks] == expected
    assert {t.endpoint for t in tasks} == {"GET /orders/{order_id}"}
    assert {t.parent_id for t in tasks} == {"hyp_x"}


def test_untestable_tasks_are_skipped_with_a_reason(endpoints):
    tasks = generate_subtasks(endpoints)
    skip_untestable(tasks, allow_mutating=False, auth_token=None)
    notes = {t.test_case.method: t.note for t in tasks if t.category == "normal"}
    assert "changes data" in notes["PUT"] and "valid token" in notes["GET"]
    # Checking that a missing token is rejected does not need a valid one
    assert all(t.status == "pending" for t in tasks if t.category == "auth")


def test_nothing_is_skipped_when_allowed(endpoints):
    tasks = generate_subtasks(endpoints, auth_token="secret")
    skip_untestable(tasks, allow_mutating=True, auth_token="secret")
    assert all(t.status == "pending" for t in tasks)


def test_postman_requests_are_matched_and_deduplicated(endpoints):
    existing = generate_subtasks(endpoints, auth_token="secret")
    auth = [{"key": "Authorization", "value": "Bearer {{token}}"}]

    def item(url):
        return {"name": "saved", "request": {"method": "GET", "header": auth, "url": url}}

    collection = {"item": [
        item("{{base}}/orders/o-2?depth=4"),
        item("{{base}}/orders/o-2?depth=4"),
        item("{{base}}/orders/o-1?depth=6"),  # the generated baseline request
    ]}
    (task,) = postman_tasks(collection, endpoints, existing, "secret")
    assert task.endpoint == "GET /orders/{order_id}"
    assert task.test_case.path == "/orders/o-2"
    assert task.test_case.headers["Authorization"] == "Bearer secret"


def test_curl_command_is_complete_and_hides_the_token():
    command = curl_command({
        "method": "get",
        "url": "http://api.test/orders",
        "query": {"depth": 0, "filter": None},
        "headers": {"Authorization": "[REDACTED_SECRET]"},
    })
    assert command == (
        "curl -X GET 'http://api.test/orders?depth=0&filter=' -H \"Authorization: Bearer $API_TOKEN\""
    )


def test_fixed_tool_args_win_over_the_test_case():
    task = SubTask(id="t", endpoint="/x", category="infra", tool_args={"code": "print(1)"})
    assert build_tool_args(task, "http://api.test") == {"code": "print(1)"}


@pytest.mark.parametrize("checks", [
    [check_service_available(503), check_status_code(503, [200])],
    [check_status_code(200, [400]), check_non_empty("")],
])
def test_outages_and_empty_successes_are_not_defects(checks):
    task = SubTask(id="t", endpoint="/x", category="normal", test_case=ApiTestCase(
        method="GET", path="/x", expectation=Expectation(status_codes=[200])))
    critique = classify_result(task, checks, ExecResult(call_id="c", tool="http_request", status="ok"))
    assert (critique.issue_type, critique.suggested_action) == ("infra_failure", "retry_same")


def test_valid_text_is_not_reported_as_invalid():
    """In a URL, 12345 and the empty string are both valid values for a free-text parameter."""
    def values(schema):
        spec = {"openapi": "3.0.3", "paths": {"/s": {"get": {
            "parameters": [{"name": "q", "in": "query", "schema": schema}],
            "responses": {"200": {"description": "ok"}, "400": {"description": "bad"}}}}}}
        return [t.test_case.mutated_value for t in generate_subtasks(parse_openapi(spec)) if t.test_case.mutated_field]

    assert values({"type": "string"}) == []
    assert values({"type": "string", "enum": ["a", "b"]}) == [None, "invalid_string_val"]
    assert values({"type": "integer"}) == [None, "invalid_string_val"]


def test_generated_python_cannot_see_api_keys(monkeypatch):
    from app.tools.run_python import RunPythonArgs, execute_run_python
    monkeypatch.setenv("GEMINI_API_KEY", "do-not-leak")
    result = execute_run_python(RunPythonArgs(code="import os; print(dict(os.environ))"))
    assert result.status == "ok"
    assert "do-not-leak" not in result.stdout
