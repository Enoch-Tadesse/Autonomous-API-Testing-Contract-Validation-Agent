from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field


class FindingMetricData(BaseModel):
    finding_id: str
    status: str = "confirmed"  # "confirmed", "suspected", etc.
    classification: Optional[str] = None
    endpoint: Optional[str] = None
    matched_seeded_bug: Optional[str] = None
    has_valid_evidence: bool = True
    has_repro_command: bool = True


class ClaimMetricData(BaseModel):
    claim_id: str
    evidence_ids: List[str] = Field(default_factory=list)
    evidence_resolves: bool = True


class ScenarioRunResult(BaseModel):
    scenario_id: str
    category: str
    status: str = "complete"  # "complete", "partial", "failed", "awaiting_input"
    steps_used: int = 0
    tool_calls_used: int = 0
    retries_used: int = 0
    replans_used: int = 0
    seeded_bugs: List[str] = Field(default_factory=list)
    findings: List[FindingMetricData] = Field(default_factory=list)
    claims: List[ClaimMetricData] = Field(default_factory=list)
    fired_faults: List[Dict[str, Any]] = Field(default_factory=list)
    recoverable_faults: int = 0
    recovered_faults: int = 0
    tool_failures: int = 0
    recovered_tool_failures: int = 0
    passed_predicates: bool = True
    failed_predicate: Optional[str] = None
    has_exception: bool = False
    wall_time_s: float = 0.0
    over_budget: bool = False
    tests_planned: int = 0
    tests_run: int = 0
    tests_passed: int = 0
    llm_calls: int = 0
    llm_failures: int = 0
    llm_last_error: Optional[str] = None
    trace: List[Dict[str, Any]] = Field(default_factory=list)


class EvaluationMetrics(BaseModel):
    task_success_rate: float
    average_step_count: float
    average_step_count_by_category: Dict[str, float] = Field(default_factory=dict)
    self_correction_recovery_rate: float
    tool_recovery_rate: float
    bug_detection_rate: float
    false_positive_rate: float
    evidence_coverage: float
    citation_validity: float
    budget_safety: float
    steps_per_test: float = 0.0


def compute_metrics(runs: List[ScenarioRunResult]) -> EvaluationMetrics:
    if not runs:
        return EvaluationMetrics(
            task_success_rate=0.0,
            average_step_count=0.0,
            average_step_count_by_category={},
            self_correction_recovery_rate=1.0,
            tool_recovery_rate=1.0,
            bug_detection_rate=1.0,
            false_positive_rate=0.0,
            evidence_coverage=1.0,
            citation_validity=1.0,
            budget_safety=1.0,
        )

    total_runs = len(runs)

    # 1. Task success rate
    success_count = sum(1 for r in runs if r.passed_predicates and not r.has_exception)
    task_success_rate = success_count / total_runs

    # 2. Average step count (overall and per category)
    total_steps = sum(r.steps_used for r in runs)
    average_step_count = total_steps / total_runs

    cat_steps: Dict[str, List[int]] = {}
    for r in runs:
        cat_steps.setdefault(r.category, []).append(r.steps_used)
    average_step_count_by_category = {
        cat: (sum(steps) / len(steps)) for cat, steps in cat_steps.items()
    }

    # 3. Self-correction recovery rate
    total_recoverable = sum(r.recoverable_faults for r in runs)
    total_recovered = sum(r.recovered_faults for r in runs)
    if total_recoverable > 0:
        self_correction_recovery_rate = total_recovered / total_recoverable
    else:
        self_correction_recovery_rate = 1.0

    # 4. Tool recovery rate
    total_tool_failures = sum(r.tool_failures for r in runs)
    total_tool_recovered = sum(r.recovered_tool_failures for r in runs)
    if total_tool_failures > 0:
        tool_recovery_rate = total_tool_recovered / total_tool_failures
    else:
        tool_recovery_rate = 1.0

    # 5. Bug detection rate, counted per run so that a miss in one run is not hidden by a hit in
    # another. Budget scenarios stop early on purpose and are left out.
    seeded = [(r, bug) for r in runs if r.category not in ("budget", "ambiguous") for bug in r.seeded_bugs]
    detected = [
        bug for r, bug in seeded
        if any(f.status == "confirmed" and f.matched_seeded_bug == bug for f in r.findings)
    ]
    bug_detection_rate = len(detected) / len(seeded) if seeded else 1.0

    # 6. False positive rate
    all_confirmed = [f for r in runs for f in r.findings if f.status == "confirmed"]
    if all_confirmed:
        unmatched_confirmed = [f for f in all_confirmed if not f.matched_seeded_bug]
        false_positive_rate = len(unmatched_confirmed) / len(all_confirmed)
    else:
        false_positive_rate = 0.0

    # 7. Evidence coverage
    all_findings = [f for r in runs for f in r.findings]
    if all_findings:
        with_evidence = [
            f for f in all_findings if f.has_valid_evidence and f.has_repro_command
        ]
        evidence_coverage = len(with_evidence) / len(all_findings)
    else:
        evidence_coverage = 1.0

    # 8. Citation validity
    all_claims = [c for r in runs for c in r.claims]
    if all_claims:
        resolving_claims = [c for c in all_claims if c.evidence_resolves]
        citation_validity = len(resolving_claims) / len(all_claims)
    else:
        citation_validity = 1.0

    # 9. Budget safety: runs that ended cleanly and within their limits / total
    budget_safety = sum(1 for r in runs if not r.has_exception and not r.over_budget) / total_runs

    tests_run = sum(r.tests_run for r in runs)

    return EvaluationMetrics(
        task_success_rate=task_success_rate,
        average_step_count=average_step_count,
        average_step_count_by_category=average_step_count_by_category,
        self_correction_recovery_rate=self_correction_recovery_rate,
        tool_recovery_rate=tool_recovery_rate,
        bug_detection_rate=bug_detection_rate,
        false_positive_rate=false_positive_rate,
        evidence_coverage=evidence_coverage,
        citation_validity=citation_validity,
        budget_safety=budget_safety,
        steps_per_test=total_steps / tests_run if tests_run else 0.0,
    )
