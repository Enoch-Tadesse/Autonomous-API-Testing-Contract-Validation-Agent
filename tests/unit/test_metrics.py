import pytest
from eval.metrics import (
    ScenarioRunResult,
    FindingMetricData,
    ClaimMetricData,
    EvaluationMetrics,
    compute_metrics,
)


def test_compute_metrics_hand_calculated_fixture():
    """
    Test compute_metrics with hand-calculated expected values:
    5 scenario runs across categories.
    """
    runs = [
        # Scenario 1: H01 (happy_path)
        ScenarioRunResult(
            scenario_id="H01",
            category="happy_path",
            status="complete",
            steps_used=10,
            tool_calls_used=4,
            retries_used=0,
            replans_used=0,
            seeded_bugs=[],
            findings=[],
            claims=[
                ClaimMetricData(claim_id="cl_1", evidence_ids=["ev_1"], evidence_resolves=True),
                ClaimMetricData(claim_id="cl_2", evidence_ids=["ev_2"], evidence_resolves=True),
            ],
            fired_faults=[],
            recoverable_faults=0,
            recovered_faults=0,
            tool_failures=0,
            recovered_tool_failures=0,
            passed_predicates=True,
            failed_predicate=None,
            has_exception=False,
        ),
        # Scenario 2: B01 (seeded_bug)
        ScenarioRunResult(
            scenario_id="B01",
            category="seeded_bug",
            status="complete",
            steps_used=20,
            tool_calls_used=8,
            retries_used=0,
            replans_used=1,
            seeded_bugs=["BUG_RADIUS_MIN"],
            findings=[
                FindingMetricData(
                    finding_id="f_1",
                    status="confirmed",
                    matched_seeded_bug="BUG_RADIUS_MIN",
                    has_valid_evidence=True,
                    has_repro_command=True,
                )
            ],
            claims=[
                ClaimMetricData(claim_id="cl_3", evidence_ids=["ev_3"], evidence_resolves=True),
            ],
            fired_faults=[],
            recoverable_faults=0,
            recovered_faults=0,
            tool_failures=0,
            recovered_tool_failures=0,
            passed_predicates=True,
            failed_predicate=None,
            has_exception=False,
        ),
        # Scenario 3: F01 (fault)
        ScenarioRunResult(
            scenario_id="F01",
            category="fault",
            status="complete",
            steps_used=15,
            tool_calls_used=6,
            retries_used=1,
            replans_used=0,
            seeded_bugs=[],
            findings=[],
            claims=[],
            fired_faults=[{"tool": "http_request", "fault": "timeout"}],
            recoverable_faults=1,
            recovered_faults=1,
            tool_failures=1,
            recovered_tool_failures=1,
            passed_predicates=True,
            failed_predicate=None,
            has_exception=False,
        ),
        # Scenario 4: B02 (seeded_bug) - Missed detection, failed predicate
        ScenarioRunResult(
            scenario_id="B02",
            category="seeded_bug",
            status="complete",
            steps_used=25,
            tool_calls_used=10,
            retries_used=0,
            replans_used=0,
            seeded_bugs=["BUG_DISTANCE_STRING"],
            findings=[],
            claims=[],
            fired_faults=[],
            recoverable_faults=0,
            recovered_faults=0,
            tool_failures=0,
            recovered_tool_failures=0,
            passed_predicates=False,
            failed_predicate="Expected confirmed schema_mismatch for BUG_DISTANCE_STRING",
            has_exception=False,
        ),
        # Scenario 5: X01 (budget)
        ScenarioRunResult(
            scenario_id="X01",
            category="budget",
            status="partial",
            steps_used=30,
            tool_calls_used=12,
            retries_used=0,
            replans_used=1,
            seeded_bugs=[],
            findings=[],
            claims=[],
            fired_faults=[],
            recoverable_faults=0,
            recovered_faults=0,
            tool_failures=0,
            recovered_tool_failures=0,
            passed_predicates=True,
            failed_predicate=None,
            has_exception=False,
        ),
    ]

    metrics: EvaluationMetrics = compute_metrics(runs)

    # 1. Task success rate: 4 passed / 5 total = 0.80
    assert metrics.task_success_rate == pytest.approx(0.80, abs=1e-3)

    # 2. Average step count: (10 + 20 + 15 + 25 + 30) / 5 = 20.0
    assert metrics.average_step_count == pytest.approx(20.0, abs=1e-3)
    assert metrics.average_step_count_by_category["happy_path"] == pytest.approx(10.0, abs=1e-3)
    assert metrics.average_step_count_by_category["seeded_bug"] == pytest.approx(22.5, abs=1e-3)
    assert metrics.average_step_count_by_category["fault"] == pytest.approx(15.0, abs=1e-3)
    assert metrics.average_step_count_by_category["budget"] == pytest.approx(30.0, abs=1e-3)

    # 3. Self-correction recovery rate: 1 recovered / 1 recoverable = 1.0
    assert metrics.self_correction_recovery_rate == pytest.approx(1.0, abs=1e-3)

    # 4. Tool recovery rate: 1 recovered / 1 tool failure = 1.0
    assert metrics.tool_recovery_rate == pytest.approx(1.0, abs=1e-3)

    # 5. Bug detection rate: 1 confirmed / 2 seeded present = 0.50
    assert metrics.bug_detection_rate == pytest.approx(0.50, abs=1e-3)

    # 6. False positive rate: 0 unseeded confirmed / 1 confirmed = 0.0
    assert metrics.false_positive_rate == pytest.approx(0.0, abs=1e-3)

    # 7. Evidence coverage: 1 finding with valid evidence & repro / 1 total = 1.0
    assert metrics.evidence_coverage == pytest.approx(1.0, abs=1e-3)

    # 8. Citation validity: 3 resolving claims / 3 total claims = 1.0
    assert metrics.citation_validity == pytest.approx(1.0, abs=1e-3)

    # 9. Budget safety: 5 runs without exception / 5 total = 1.0
    assert metrics.budget_safety == pytest.approx(1.0, abs=1e-3)


def test_compute_metrics_empty_defaults():
    metrics = compute_metrics([])
    assert metrics.task_success_rate == 0.0
    assert metrics.average_step_count == 0.0
    assert metrics.bug_detection_rate == 1.0
    assert metrics.false_positive_rate == 0.0
    assert metrics.self_correction_recovery_rate == 1.0
    assert metrics.evidence_coverage == 1.0
    assert metrics.citation_validity == 1.0
    assert metrics.budget_safety == 1.0


def test_compute_metrics_false_positives_and_fault_failures():
    runs = [
        ScenarioRunResult(
            scenario_id="H01",
            category="happy_path",
            status="failed",
            steps_used=12,
            tool_calls_used=5,
            retries_used=2,
            replans_used=0,
            seeded_bugs=[],
            findings=[
                FindingMetricData(
                    finding_id="fp_1",
                    status="confirmed",
                    matched_seeded_bug=None,  # False positive!
                    has_valid_evidence=True,
                    has_repro_command=False,  # Repro command missing
                )
            ],
            claims=[
                ClaimMetricData(claim_id="cl_bad", evidence_ids=["ev_missing"], evidence_resolves=False),
            ],
            fired_faults=[],
            recoverable_faults=2,
            recovered_faults=1,
            tool_failures=2,
            recovered_tool_failures=1,
            passed_predicates=False,
            failed_predicate="False positive defect detected",
            has_exception=True,
        )
    ]
    metrics = compute_metrics(runs)
    assert metrics.task_success_rate == 0.0
    assert metrics.false_positive_rate == 1.0
    assert metrics.evidence_coverage == 0.0
    assert metrics.citation_validity == 0.0
    assert metrics.self_correction_recovery_rate == 0.5
    assert metrics.tool_recovery_rate == 0.5
    assert metrics.budget_safety == 0.0
