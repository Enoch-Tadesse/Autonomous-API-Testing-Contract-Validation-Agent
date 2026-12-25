from __future__ import annotations
import re
import uuid
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel
from app.agent.state import CheckResult, Critique, ExecResult, Finding, SubTask



def evaluate_finding(
    endpoint: str,
    classification: Literal["contract_violation", "schema_mismatch", "auth_defect", "server_error", "pagination_defect", "other"],
    expected: str,
    actual: str,
    basis: Literal["documented", "inferred_source", "inferred_prose"],
    evidence_ids: List[str],
    repro: List[str],
    finding_id: Optional[str] = None,
    semantic_only: bool = False,
    infra_failure: bool = False,
    parameter: Optional[str] = None,
) -> Finding:
    f_id = finding_id or f"f_{uuid.uuid4().hex[:6]}"

    # Severity determination
    if classification in ("server_error", "auth_defect"):
        severity: Literal["low", "medium", "high"] = "high"
    elif classification in ("contract_violation", "schema_mismatch", "pagination_defect"):
        severity = "medium"
    else:
        severity = "low"

    # Status rules according to testing_guide.md section 3.6:
    # - Documented oracle failure reproduced twice becomes confirmed.
    # - Same failure seen once becomes suspected.
    # - Inferred expectation never exceeds suspected, even when reproduced twice.
    # - Semantic-only verdict never produces confirmed.
    # - Infra failure becomes inconclusive.
    if infra_failure:
        status: Literal["confirmed", "suspected", "inconclusive"] = "inconclusive"
    elif semantic_only:
        status = "suspected"
    elif basis in ("inferred_source", "inferred_prose"):
        status = "suspected"
    elif basis == "documented":
        if len(evidence_ids) >= 2:
            status = "confirmed"
        elif len(evidence_ids) == 1:
            status = "suspected"
        else:
            status = "inconclusive"
    else:
        status = "suspected"

    return Finding(
        id=f_id,
        classification=classification,
        status=status,
        severity=severity,
        endpoint=endpoint,
        parameter=parameter,
        expected=expected,
        actual=actual,
        expectation_basis=basis,
        evidence_ids=evidence_ids,
        repro=repro,
    )


def classify_result(
    subtask: SubTask,
    checks: List[CheckResult],
    last_exec: Optional[ExecResult] = None,
    feedback_context: str = "",
) -> Critique:
    failed_checks = [c for c in checks if not c.passed]

    # If all checks pass
    if not failed_checks and (not last_exec or last_exec.status == "ok"):
        return Critique(
            subtask_id=subtask.id,
            issue_type="ok",
            feedback="All checks passed.",
            suggested_action="accept",
        )

    # Check for safety gate blocked executions
    if last_exec and last_exec.status == "blocked":
        return Critique(
            subtask_id=subtask.id,
            issue_type="ok",
            feedback=f"Execution blocked by safety policy: {last_exec.error}",
            suggested_action="accept",
        )

    # 1. Check for infrastructure failures (timeouts, transport, 502-504, empty success bodies).
    # An empty 2xx gives no evidence about the contract, so it is retried and never called a defect.
    infra_fail = next(
        (c for c in failed_checks if c.name in ("timeout_or_transport", "service_available", "non_empty")), None
    )
    arg_error = bool(last_exec and last_exec.status == "arg_error")
    if (last_exec and last_exec.status in ("timeout", "tool_error")) or (infra_fail and not arg_error):
        return Critique(
            subtask_id=subtask.id,
            issue_type="infra_failure",
            feedback=f"Infrastructure or transport failure: {infra_fail.detail if infra_fail else last_exec.error}",
            suggested_action="retry_same",
        )

    # 2. Check for construction errors (arg_error or malformed request syntax unrelated to mutation)
    if last_exec and last_exec.status == "arg_error":
        return Critique(
            subtask_id=subtask.id,
            issue_type="test_construction_error",
            feedback=f"Argument or construction error: {last_exec.error}",
            suggested_action="adjust_args",
        )

    # 3. Check for API defects or test construction errors
    status_fail = next((c for c in failed_checks if c.name == "status_code"), None)
    schema_fail = next((c for c in failed_checks if c.name == "schema"), None)
    range_fail = next((c for c in failed_checks if c.name == "range"), None)
    pag_fail = next((c for c in failed_checks if c.name == "pagination"), None)

    # A refusal of an input that the agent made up, or of the credential it was given, says nothing about the API
    case = subtask.test_case
    actual = re.search(r"got (\d{3})$", status_fail.detail) if status_fail else None
    if case and actual:
        wants_success = any(200 <= code < 300 for code in case.expectation.status_codes)
        reason = None
        if case.guessed and int(actual[1]) in (400, 404, 409, 410, 422):
            reason = f"the contract gives no example for {', '.join(case.guessed)}, so the agent had to make one up"
        elif case.headers and wants_success and int(actual[1]) in (401, 403):
            reason = "the API refused the token it was given"
        if reason:
            return Critique(
                subtask_id=subtask.id,
                issue_type="ambiguous_contract",
                feedback=f"The API answered {actual[1]}, but {reason}.",
                suggested_action="accept",
            )

    if status_fail and subtask.test_case and subtask.test_case.expectation:
        exp_codes = subtask.test_case.expectation.status_codes
        if 200 in exp_codes and not any(c in exp_codes for c in (400, 422)):
            if "got 400" in status_fail.detail or "got 422" in status_fail.detail:
                return Critique(
                    subtask_id=subtask.id,
                    issue_type="test_construction_error",
                    feedback=f"Request rejected with 400/422 on expected 200 (test construction error): {status_fail.detail}",
                    suggested_action="adjust_args",
                )

    if status_fail or schema_fail or range_fail or pag_fail:
        fail_detail = (status_fail or schema_fail or range_fail or pag_fail).detail  # type: ignore
        return Critique(
            subtask_id=subtask.id,
            issue_type="api_defect",
            feedback=f"Contract or oracle violation detected: {fail_detail}",
            suggested_action="retry_same",  # confirm defect on next rerun
        )

    # 4. Fallback for other failures
    first_fail = failed_checks[0] if failed_checks else None
    return Critique(
        subtask_id=subtask.id,
        issue_type="api_defect" if first_fail else "ok",
        feedback=first_fail.detail if first_fail else feedback_context,
        suggested_action="adjust_args" if first_fail else "accept",
    )


from pydantic import BaseModel, Field


class PlannerOutput(BaseModel):
    tasks_order: List[str] = Field(description="List of subtask IDs in prioritized execution order, placing baseline and high-risk boundary cases first")
    rationale: str = Field(description="Explanation of the prioritization strategy")
    meta_actions: List[Any] = Field(default_factory=list, description="Optional meta-actions (e.g. clarifications, test delegations)")


class ToolInvocation(BaseModel):
    tool: str = Field(description="Name of the tool to execute, typically 'http_request'")
    args: Dict[str, Any] = Field(description="Dictionary of arguments matching the target tool's schema")
    rationale: str = Field(description="Brief technical rationale for this tool call and argument selection")


class RecommendationItem(BaseModel):
    title: str = Field(description="What to change, in up to eight words")
    description: str = Field(description="One plain sentence that says how to fix it")


class ReportNarrative(BaseModel):
    summary: str = Field(description="At most two plain sentences about what works and what is broken")
    recommendations: List[RecommendationItem] = Field(default_factory=list, description="At most one per finding")

