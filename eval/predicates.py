"""Pass criteria for evaluation scenarios. Every key used in a scenario's `expect` must be handled here."""
from __future__ import annotations
from typing import Any, Dict, List, Optional

from app.agent.state import Evidence, Finding, SubTask

SUPPORTED_EXPECTATIONS = {
    "status", "confirmed_findings", "max_confirmed_findings", "suspected_findings", "suspected_conflict",
    "all_runnable_tests_pass", "min_tests_passed", "passing_categories", "no_duplicate_pagination",
    "unaffected_endpoints_pass", "postman_tests", "follow_up_values", "interactive_pause", "clarifications",
    "inconclusive_reason", "recovery_events", "recovered_tasks", "untested_objectives", "max_tool_calls",
    "min_evidence_coverage",
}


def _matches(finding: Finding, expected: Dict[str, Any]) -> bool:
    return (
        finding.classification == expected.get("classification", finding.classification)
        and finding.endpoint == expected.get("endpoint", finding.endpoint).split()[-1]
        and finding.parameter == expected.get("mutated_field", finding.parameter)
        and finding.expectation_basis == expected.get("basis", finding.expectation_basis)
        and expected.get("actual_contains", "") in finding.actual
    )


def _runnable(plan: Dict[str, SubTask]) -> List[SubTask]:
    """Tests the run was able to perform, leaving out those skipped up front."""
    return [t for t in plan.values() if not (t.note or "").startswith("Skipped")]


def _pagination_problem(plan: Dict[str, SubTask], evidence: Dict[str, Evidence]) -> Optional[str]:
    pages: Dict[int, List[str]] = {}
    for ev in evidence.values():
        task = plan.get(ev.subtask_id or "")
        body = ev.response.get("body")
        if task and task.category == "pagination" and isinstance(body, dict):
            pages[int(body.get("page", 0))] = [item["id"] for item in body.get("items", [])]
    if not pages.get(1) or not pages.get(2):
        return "Expected items on pages 1 and 2 of the pagination walk"
    if set(pages[1]) & set(pages[2]):
        return "Pages 1 and 2 share items"
    return None


def first_failure(
    expect: Dict[str, Any],
    state: Dict[str, Any],
    recovered_tasks: List[str],
    pauses: int,
    evidence_coverage: float,
) -> Optional[str]:
    """Return a description of the first unmet expectation, or None when the scenario passes."""
    unknown = set(expect) - SUPPORTED_EXPECTATIONS
    if unknown:
        raise ValueError(f"Unsupported expectations: {sorted(unknown)}")

    plan: Dict[str, SubTask] = state.get("plan", {})
    findings: List[Finding] = list(state.get("findings", {}).values())
    evidence: Dict[str, Evidence] = state.get("tool_evidence", {})
    confirmed = [f for f in findings if f.status == "confirmed"]
    suspected = [f for f in findings if f.status == "suspected"]
    passed = [t for t in plan.values() if t.outcome == "pass"]

    if state.get("status") != expect["status"]:
        return f"Expected status '{expect['status']}', got '{state.get('status')}'"

    limit = expect.get("max_confirmed_findings")
    if limit is not None and len(confirmed) > limit:
        return f"Expected at most {limit} confirmed findings, got {[f.id for f in confirmed]}"
    for expected in expect.get("confirmed_findings") or []:
        if not any(_matches(f, expected) for f in confirmed):
            return f"Missing confirmed finding {expected}; got {[f.id for f in confirmed]}"
    for expected in expect.get("suspected_findings") or []:
        if not any(_matches(f, expected) for f in suspected):
            return f"Missing suspected finding {expected}; got {[f.id for f in suspected]}"
    conflict = expect.get("suspected_conflict")
    if conflict and not any(
        f.parameter == conflict["parameter"] and all(s in f.expected + f.actual for s in conflict["sources"])
        for f in suspected
    ):
        return f"Missing suspected conflict citing {conflict['sources']} for '{conflict['parameter']}'"

    if expect.get("all_runnable_tests_pass"):
        failed = [f"{t.id} ({t.outcome})" for t in _runnable(plan) if t.outcome != "pass"]
        if failed or not passed:
            return f"Expected every runnable test to pass; these did not: {failed[:5]}"
    if len(passed) < expect.get("min_tests_passed", 0):
        return f"Expected at least {expect['min_tests_passed']} passing tests, got {len(passed)}"
    for category in expect.get("passing_categories") or []:
        if not any(t.category == category for t in passed):
            return f"No passing '{category}' test"
    if expect.get("no_duplicate_pagination"):
        problem = _pagination_problem(plan, evidence)
        if problem:
            return problem
    broken_path = expect.get("unaffected_endpoints_pass")
    if broken_path:
        others = [t for t in _runnable(plan) if broken_path not in t.endpoint]
        failed = [t.id for t in others if t.outcome != "pass"]
        if failed or not others:
            return f"Tests of unaffected endpoints did not pass: {failed[:5]}"
    if "postman_tests" in expect:
        count = sum(1 for t in passed if t.id.startswith("pm_"))
        if count != expect["postman_tests"]:
            return f"Expected {expect['postman_tests']} passing Postman tests, got {count}"
    if "follow_up_values" in expect:
        values = {t.test_case.mutated_value for t in plan.values()
                  if t.parent_id and t.test_case and t.status == "completed"}
        if not set(expect["follow_up_values"]) <= values:
            return f"Expected follow-ups for {expect['follow_up_values']}, got {sorted(values)}"

    if expect.get("interactive_pause") and not pauses:
        return "The run never paused for clarification"
    if len(state.get("clarifications") or []) != expect.get("clarifications", len(state.get("clarifications") or [])):
        return f"Expected {expect['clarifications']} clarifications, got {len(state['clarifications'])}"
    reason = expect.get("inconclusive_reason")
    if reason and not any(t.outcome == "inconclusive" and reason in (t.note or "") for t in plan.values()):
        return f"No inconclusive test gives '{reason}' as its reason"

    if len(recovered_tasks) < expect.get("recovery_events", 0):
        return f"Expected at least {expect['recovery_events']} recoveries, got {len(recovered_tasks)}"
    missing = set(expect.get("recovered_tasks") or []) - set(recovered_tasks)
    if missing:
        return f"These tasks did not recover: {sorted(missing)}"
    if expect.get("untested_objectives") and not any(t.status == "pending" for t in plan.values()):
        return "Expected untested objectives after the budget ran out"
    used = state["budget"].tool_calls_used
    if used > expect.get("max_tool_calls", used):
        return f"Used {used} tool calls, limit {expect['max_tool_calls']}"
    if evidence_coverage < expect.get("min_evidence_coverage", 0.0):
        return f"Evidence coverage {evidence_coverage:.0%} is below {expect['min_evidence_coverage']:.0%}"
    return None
