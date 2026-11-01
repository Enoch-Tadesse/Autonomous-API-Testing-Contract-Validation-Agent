import pytest
from app.report.builder import evaluate_finding, classify_result
from app.agent.state import SubTask, CheckResult, ExecResult, Evidence, Expectation


@pytest.mark.unit
def test_finding_documented_reproduced_twice_confirmed():
    # Documented oracle failure seen twice -> confirmed
    f = evaluate_finding(
        endpoint="GET /v1/restaurants/nearby",
        classification="contract_violation",
        expected="400 Bad Request",
        actual="200 OK",
        basis="documented",
        evidence_ids=["e_001", "e_002"],
        repro=["curl http://localhost:9000/v1/restaurants/nearby?radius=-100"],
    )
    assert f.status == "confirmed"
    assert f.classification == "contract_violation"
    assert f.expectation_basis == "documented"
    assert len(f.evidence_ids) == 2


@pytest.mark.unit
def test_finding_documented_seen_once_suspected():
    # Documented failure seen once -> suspected
    f = evaluate_finding(
        endpoint="GET /v1/restaurants/nearby",
        classification="contract_violation",
        expected="400 Bad Request",
        actual="200 OK",
        basis="documented",
        evidence_ids=["e_001"],
        repro=["curl http://localhost:9000/v1/restaurants/nearby?radius=-100"],
    )
    assert f.status == "suspected"


@pytest.mark.unit
def test_finding_inferred_basis_never_exceeds_suspected():
    # Inferred basis reproduced twice -> still capped at suspected
    f_source = evaluate_finding(
        endpoint="GET /v1/restaurants/nearby",
        classification="contract_violation",
        expected="400 Bad Request",
        actual="200 OK",
        basis="inferred_source",
        evidence_ids=["e_001", "e_002", "e_003"],
        repro=["curl http://localhost:9000/v1/restaurants/nearby?radius=-100"],
    )
    assert f_source.status == "suspected"

    f_prose = evaluate_finding(
        endpoint="GET /v1/restaurants/nearby",
        classification="contract_violation",
        expected="400 Bad Request",
        actual="200 OK",
        basis="inferred_prose",
        evidence_ids=["e_001", "e_002"],
        repro=["curl http://localhost:9000/v1/restaurants/nearby?radius=-100"],
    )
    assert f_prose.status == "suspected"


@pytest.mark.unit
def test_finding_semantic_only_never_confirmed():
    # Semantic only verdict -> capped at suspected
    f_semantic = evaluate_finding(
        endpoint="GET /v1/restaurants/nearby",
        classification="other",
        expected="Nearby restaurants",
        actual="Unrelated search results",
        basis="documented",
        evidence_ids=["e_001", "e_002"],
        repro=["curl http://localhost:9000/v1/restaurants/nearby"],
        semantic_only=True,
    )
    assert f_semantic.status == "suspected"


@pytest.mark.unit
def test_finding_infra_failure_is_inconclusive():
    # Infra failure -> inconclusive
    f_infra = evaluate_finding(
        endpoint="GET /v1/restaurants/nearby",
        classification="server_error",
        expected="200 OK",
        actual="503 Service Unavailable / Timeout",
        basis="documented",
        evidence_ids=["e_001"],
        repro=["curl http://localhost:9000/v1/restaurants/nearby"],
        infra_failure=True,
    )
    assert f_infra.status == "inconclusive"


@pytest.mark.unit
def test_classify_result_all_branches():
    subtask = SubTask(
        id="t_001",
        endpoint="GET /v1/restaurants/nearby",
        category="normal",
        objective="Verify nearby",
        priority=1,
    )

    # 1. OK
    c_ok = classify_result(subtask, checks=[CheckResult(name="status_code", passed=True, detail="ok")])
    assert c_ok.issue_type == "ok"
    assert c_ok.suggested_action == "accept"

    # 2. Infra failure
    c_infra = classify_result(
        subtask,
        checks=[CheckResult(name="timeout_or_transport", passed=False, detail="status timeout")],
        last_exec=ExecResult(call_id="c1", tool="http_request", status="timeout"),
    )
    assert c_infra.issue_type == "infra_failure"
    assert c_infra.suggested_action == "retry_same"

    # 3. Test construction error
    c_const = classify_result(
        subtask,
        checks=[],
        last_exec=ExecResult(call_id="c1", tool="http_request", status="arg_error", error="invalid radius type"),
    )
    assert c_const.issue_type == "test_construction_error"
    assert c_const.suggested_action == "adjust_args"

    # 4. API defect
    c_defect = classify_result(
        subtask,
        checks=[CheckResult(name="status_code", passed=False, detail="expected 400, got 200")],
        last_exec=ExecResult(call_id="c1", tool="http_request", status="ok"),
    )
    assert c_defect.issue_type == "api_defect"

