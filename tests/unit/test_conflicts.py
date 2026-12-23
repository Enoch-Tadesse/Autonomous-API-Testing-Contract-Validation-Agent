from __future__ import annotations
import pytest

from app.agent.planning import apply_document_limit, disputed_tasks
from app.spec.conflicts import find_document_conflicts, find_source_conflicts
from app.spec.parser import parse_openapi
from app.tools.generators import generate_subtasks

SPEC = {
    "openapi": "3.0.3",
    "paths": {
        "/items": {
            "get": {
                "parameters": [
                    {"name": "limit", "in": "query", "required": True,
                     "schema": {"type": "integer", "minimum": 1, "maximum": 50}},
                    {"name": "page_size", "in": "query", "schema": {"type": "integer", "minimum": 1}},
                ],
                "responses": {"200": {"description": "ok"}, "400": {"description": "bad"}},
            }
        }
    },
}


@pytest.fixture
def endpoints():
    return parse_openapi(SPEC)


@pytest.mark.parametrize("text", [
    "Limit maximum is 1,000.",
    "The maximum limit is 1000 items",
    "limit must not exceed 1000",
    "The limit can be up to 1000 per request.",
])
def test_document_limit_is_found_in_prose(endpoints, text):
    (conflict,) = find_document_conflicts(endpoints, text)
    assert (conflict.parameter, conflict.field) == ("limit", "maximum")
    assert (conflict.spec_value, conflict.other_value) == (50, 1000)


@pytest.mark.parametrize("text", [
    None,
    "",
    "limit maximum is 50",
    "Results are sorted by name.",
    "The rate limit resets hourly. Maximum upload size is 900.",
])
def test_no_conflict_without_a_disagreement(endpoints, text):
    assert find_document_conflicts(endpoints, text) == []


@pytest.mark.parametrize("answer,expected", [
    ("Follow the spec: 50", "spec"),
    ("50 (spec)", "spec"),
    ("1000 (document)", "document"),
    ("the document is right", "document"),
    ({"content": "1000"}, "document"),
    ("not sure", "spec"),
])
def test_answer_picks_a_source(endpoints, answer, expected):
    (conflict,) = find_document_conflicts(endpoints, "limit maximum is 1000")
    conflict.resolve(answer)
    assert conflict.resolution == expected


def test_only_boundary_tests_beyond_the_agreed_limit_are_disputed(endpoints):
    plan = {t.id: t for t in generate_subtasks(endpoints)}
    (conflict,) = find_document_conflicts(endpoints, "limit maximum is 1000")
    assert [t.test_case.mutated_value for t in disputed_tasks(plan, conflict)] == [51]


def test_document_answer_moves_boundary_tests(endpoints):
    plan = {t.id: t for t in generate_subtasks(endpoints)}
    (conflict,) = find_document_conflicts(endpoints, "limit maximum is 1000")
    apply_document_limit(plan, conflict, endpoints)

    cases = {t.test_case.mutated_value: t.test_case for t in plan.values() if t.test_case.mutated_field == "limit"}
    assert cases[1000].expectation.status_codes == [200]
    assert cases[1001].expectation.status_codes == [400]
    assert cases[1001].expectation.basis == "inferred_prose"
    assert 50 not in cases and 51 not in cases


def test_source_conflicts_cite_the_line(tmp_path, endpoints):
    (tmp_path / "main.py").write_text(
        "@app.get('/items')\n"
        "async def items(\n"
        "    limit: int = Query(None),\n"
        "    page_size: int = 10,\n"
        "): ...\n"
    )
    (conflict,) = find_source_conflicts(endpoints, str(tmp_path))
    assert (conflict.parameter, conflict.spec_value, conflict.other_value) == ("limit", True, False)
    assert conflict.other_ref == "source#main.py:3"


def test_matching_source_has_no_conflicts(tmp_path, endpoints):
    (tmp_path / "main.py").write_text("@app.get('/items')\ndef items(limit: int, page_size: int = Query(10)): ...\n")
    assert find_source_conflicts(endpoints, str(tmp_path / "main.py")) == []
