"""Run the benchmark scenarios against the bundled target API and write results.json and report.md."""
from __future__ import annotations
import argparse
import ast
import asyncio
import copy
import datetime as dt
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import yaml
from dotenv import load_dotenv
from httpx import ASGITransport
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app import db
from app.agent.graph import build_graph
from app.agent.llm import get_llm, resolve_model_name
from app.agent.state import AgentState, Budget, Finding, SubTask
from app.tools import http_request, rag_search, run_python, web_search
from eval.faults import FaultInjector, FaultRule
from eval.metrics import (
    ClaimMetricData,
    EvaluationMetrics,
    FindingMetricData,
    ScenarioRunResult,
    compute_metrics,
)
from eval.predicates import first_failure

load_dotenv()

EVAL_DIR = Path(__file__).parent
PROJECT_DIR = EVAL_DIR.parent
TRACED_SCENARIOS = {
    "F01": "recovering from a timeout",
    "B01": "confirming a defect with follow-up tests",
    "X01": "stopping when the step budget runs out",
}
INFRA_CHECKS = {"timeout_or_transport", "service_available", "non_empty"}

# Which finding proves that each seeded bug was found: classification, endpoint, parameter
BUG_SIGNATURES = {
    "BUG_RADIUS_MIN": ("contract_violation", "/v1/restaurants/nearby", "radius"),
    "BUG_LAT_RANGE": ("contract_violation", "/v1/restaurants/nearby", "lat"),
    "BUG_DISTANCE_STRING": ("schema_mismatch", "/v1/restaurants/nearby", None),
    "BUG_MISSING_LNG_500": ("server_error", "/v1/restaurants/nearby", None),
    "BUG_PAGE_DUP": ("pagination_defect", "/v1/restaurants/nearby", None),
    "BUG_AUTH_BYPASS": ("auth_defect", "/v1/favorites", None),
}


class TimeoutASGITransport(ASGITransport):
    """httpx ignores timeouts for in-process apps, so apply the read timeout here."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        timeout = request.extensions.get("timeout", {}).get("read")
        try:
            return await asyncio.wait_for(super().handle_async_request(request), timeout=timeout)
        except asyncio.TimeoutError:
            raise httpx.ReadTimeout(f"Request timed out after {timeout}s", request=request)


class MockStructuredRunnable:
    """Deterministic stand-in for an LLM. It knows nothing about the target API or its bugs."""

    CATEGORY_ORDER = ["normal", "schema", "infra", "negative", "boundary", "auth", "pagination"]

    def __init__(self, schema: Any):
        self.schema = schema

    async def ainvoke(self, prompt: Any, *args: Any, **kwargs: Any) -> Any:
        text = str(prompt)
        name = self.schema.__name__
        if name == "PlannerOutput":
            tasks = re.findall(r"^- (\S+) \[(\w+)\]", text, flags=re.MULTILINE)
            tasks.sort(key=lambda task: self.CATEGORY_ORDER.index(task[1]))
            return self.schema(tasks_order=[task_id for task_id, _ in tasks], rationale="Ordered by category")
        if name == "SemanticVerdict":
            return self.schema(answers_subtask=True, supports_claim=True, rationale="Deterministic checks passed")
        if name == "ToolInvocation":
            current = re.search(r"Current arguments:\n(.*)", text)
            tool = re.search(r"^Tool: (\S+)", text, flags=re.MULTILINE)
            return self.schema(
                tool=tool.group(1) if tool else "http_request",
                args=ast.literal_eval(current.group(1)) if current else {},
                rationale="Resend the same arguments",
            )
        return self.schema(summary="Mock model: no narrative written.", recommendations=[])


class MockChatModel:
    def with_structured_output(self, schema: Any) -> MockStructuredRunnable:
        return MockStructuredRunnable(schema)


class LLMUsage:
    """Count model calls and failures. The agent carries on without its LLM, so failures must be visible."""

    def __init__(self, factory: Any):
        self.factory = factory
        self.calls = 0
        self.failures = 0
        self.last_error: Optional[str] = None

    def __call__(self) -> "LLMUsage":
        return self

    def with_structured_output(self, schema: Any) -> Any:
        usage = self

        class Counted:
            async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
                usage.calls += 1
                try:
                    return await usage.factory().with_structured_output(schema).ainvoke(*args, **kwargs)
                except Exception as exc:
                    usage.failures += 1
                    usage.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                    raise

        return Counted()


def load_all_scenarios() -> List[Dict[str, Any]]:
    return [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted((EVAL_DIR / "scenarios").glob("*.yaml"))]


def match_finding_to_bug(finding: Finding, seeded_bugs: List[str]) -> Optional[str]:
    for bug in seeded_bugs:
        classification, endpoint, parameter = BUG_SIGNATURES[bug]
        if (finding.classification, finding.endpoint) == (classification, endpoint) and (
            parameter is None or finding.parameter == parameter
        ):
            return bug
    return None


def recovery_by_task(state: Dict[str, Any]) -> Dict[str, bool]:
    """Map each task that hit a tool or infrastructure failure to whether it passed in the end."""
    evidence = state.get("tool_evidence", {})
    failed = set()
    for call in state.get("tool_calls", []):
        ev = evidence.get(call.output_ref or "")
        checks_failed = ev and any(not c.passed and c.name in INFRA_CHECKS for c in ev.checks)
        if call.status != "ok" or checks_failed:
            failed.add(call.subtask_id)
    plan = state.get("plan", {})
    return {task_id: plan[task_id].outcome == "pass" for task_id in sorted(failed) if task_id in plan}


def build_initial_state(scenario: Dict[str, Any], spec: Dict[str, Any], run_id: str, output_dir: str) -> AgentState:
    inputs, cfg = scenario["inputs"], scenario["config"]
    spec = copy.deepcopy(spec)
    for item in inputs.get("undocumented_responses", []):
        del spec["paths"][item["path"]][item["method"]]["responses"][item["status"]]
    postman = inputs.get("postman_collection")
    source = inputs.get("source_path")
    return {
        "run_id": run_id,
        "base_url": "http://testserver",
        "config": {
            **cfg,
            "interactive": inputs.get("interactive", False),
            "allow_mutating": False,
            "db_path": os.path.join(output_dir, "app.sqlite"),
            "reports_dir": os.path.join(output_dir, "reports"),
        },
        "spec": spec,
        "source_path": str(PROJECT_DIR / source) if source else None,
        "doc_text": inputs.get("doc"),
        "postman": json.loads((PROJECT_DIR / postman).read_text(encoding="utf-8")) if postman else None,
        "seed_tasks": [SubTask(**task) for task in inputs.get("seed_tasks", [])],
        "conflicts": {},
        "plan": {},
        "plan_dirty": False,
        "current_task_id": None,
        "selected_tool": None,
        "tool_args": {},
        "last_exec": None,
        "tool_calls": [],
        "tool_evidence": {},
        "claims": [],
        "validation": None,
        "critique_feedback": [],
        "hypotheses": {},
        "findings": {},
        "retry_count": {},
        "tool_health": {},
        "budget": Budget(
            max_steps=cfg["max_steps"],
            max_tool_calls=cfg["max_tool_calls"],
            max_replans=cfg.get("max_replans", 3),
            max_wall_clock_s=cfg["max_wall_clock_s"],
            started_at=time.time(),
        ),
        "pending_meta": None,
        "meta_result": None,
        "clarifications": [],
        "decision_log": [],
        "status": "running",
    }


async def run_single_scenario(
    scenario: Dict[str, Any],
    llm_factory: Any,
    client: httpx.AsyncClient,
    spec: Dict[str, Any],
    output_dir: str,
) -> ScenarioRunResult:
    from target_api.main import app as target_app, state as target_state

    target, inputs = scenario["target"], scenario["inputs"]
    target_state.update(
        bugs=set(target["bugs"]),
        faults=set(target["faults"]),
        fault_path=target.get("fault_path"),
        fault_503_count=0,
        timeout_once_fired=False,
    )
    target_app.state.bugs = set()
    target_app.state.faults = set()

    injector = FaultInjector([FaultRule(**rule) for rule in scenario["tool_faults"]])
    originals = {
        (http_request, "execute_http_request"): http_request.execute_http_request,
        (rag_search, "execute_rag_search"): rag_search.execute_rag_search,
        (run_python, "execute_run_python"): run_python.execute_run_python,
        (web_search, "execute_web_search"): web_search.execute_web_search,
    }
    http_request._test_client = client
    for (module, name), original in originals.items():
        setattr(module, name, injector.wrap(name.removeprefix("execute_"), original))
    if "web_results" in inputs:  # keep scenarios independent of the live web
        async def recorded_web_search(args: Any) -> web_search.WebSearchResult:
            return web_search.WebSearchResult(status="ok", results=inputs["web_results"])
        web_search.execute_web_search = recorded_web_search

    run_id = f"eval_{scenario['id']}_{time.time_ns()}"
    state: Dict[str, Any] = build_initial_state(scenario, spec, run_id, output_dir)
    max_steps = scenario["config"]["max_steps"]
    usage = LLMUsage(llm_factory)
    run_config = {"configurable": {"thread_id": run_id}, "recursion_limit": max_steps * 3 + 20}
    answers = list(inputs.get("answers", []))
    pauses = 0
    error: Optional[str] = None
    start_time = time.time()

    graph = build_graph(checkpointer=MemorySaver(), llm_factory=usage)
    try:
        step_input: Any = state
        while True:
            async for _ in graph.astream(step_input, config=run_config, stream_mode="updates"):
                pass
            snapshot = await graph.aget_state(run_config)
            state = snapshot.values
            if not any(task.interrupts for task in snapshot.tasks):
                break
            pauses += 1
            if not answers:
                raise RuntimeError("The run paused more often than the scenario provides answers")
            step_input = Command(resume=answers.pop(0))
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        for (module, name), original in originals.items():
            setattr(module, name, original)
        http_request._test_client = None

    evidence = state.get("tool_evidence", {})
    findings = [
        FindingMetricData(
            finding_id=f.id,
            status=f.status,
            classification=f.classification,
            endpoint=f.endpoint,
            matched_seeded_bug=match_finding_to_bug(f, target["bugs"]),
            has_valid_evidence=bool(f.evidence_ids) and all(e in evidence for e in f.evidence_ids),
            has_repro_command=bool(f.repro),
        )
        for f in state.get("findings", {}).values()
    ]
    claims = [
        ClaimMetricData(
            claim_id=c.claim_id,
            evidence_ids=c.evidence_ids,
            evidence_resolves=bool(c.evidence_ids) and all(e in evidence for e in c.evidence_ids),
        )
        for c in state.get("claims", [])
    ]
    recovery = recovery_by_task(state)
    recovered = [task_id for task_id, ok in recovery.items() if ok]
    # Nothing can recover from a permanent fault, so those scenarios do not count towards recovery rates
    counted = {} if target.get("permanent_fault") else recovery
    calls_failed = [c for c in state.get("tool_calls", []) if c.status != "ok" and c.subtask_id in counted]
    supported = [f for f in findings if f.has_valid_evidence and f.has_repro_command]
    if error is None:
        error_or_unmet = first_failure(
            scenario["expect"], state, recovered, pauses, len(supported) / len(findings) if findings else 1.0
        )
    else:
        error_or_unmet = error

    budget = state["budget"]
    plan = state.get("plan", {}).values()
    return ScenarioRunResult(
        scenario_id=scenario["id"],
        category=scenario["category"],
        status=state.get("status", "failed"),
        steps_used=budget.steps_used,
        tool_calls_used=budget.tool_calls_used,
        tests_planned=len(plan),
        tests_run=len({c.subtask_id for c in state.get("tool_calls", [])}),
        tests_passed=sum(1 for t in plan if t.outcome == "pass"),
        retries_used=sum(state.get("retry_count", {}).values()),
        replans_used=budget.replans_used,
        seeded_bugs=target["bugs"],
        findings=findings,
        claims=claims,
        fired_faults=[event.model_dump() for event in injector.fired()],
        recoverable_faults=len(counted),
        recovered_faults=sum(counted.values()),
        tool_failures=len(calls_failed),
        recovered_tool_failures=sum(1 for c in calls_failed if counted[c.subtask_id]),
        llm_calls=usage.calls,
        llm_failures=usage.failures,
        llm_last_error=usage.last_error,
        passed_predicates=error_or_unmet is None,
        failed_predicate=error_or_unmet,
        has_exception=error is not None,
        over_budget=budget.steps_used > budget.max_steps or budget.tool_calls_used > budget.max_tool_calls,
        wall_time_s=round(time.time() - start_time, 2),
        trace=[
            entry.model_dump(include={"node", "subtask_id", "decision", "reason", "next_node"})
            for entry in state.get("decision_log", [])
        ] if scenario["id"] in TRACED_SCENARIOS else [],
    )


def _trace_excerpt(scenario_id: str, trace: List[Dict[str, Any]], limit: int = 12) -> List[Dict[str, Any]]:
    """Cut a recorded trace down to the part that shows the behaviour. Entries are never edited."""
    if scenario_id == "X01":
        return trace[-limit:]
    interesting = next(
        (i for i, entry in enumerate(trace) if "retry" in entry["decision"] or entry["decision"] == "replan"), 0
    )
    start = max(0, interesting - 2)
    return trace[start:start + limit]


def render_report_markdown(
    metrics: EvaluationMetrics, results: Dict[str, List[ScenarioRunResult]], meta: Dict[str, Any]
) -> str:
    runs = [run for scenario_runs in results.values() for run in scenario_runs]
    llm_calls = sum(r.llm_calls for r in runs)
    llm_failures = sum(r.llm_failures for r in runs)
    md = [
        "# Evaluation Report",
        "",
        f"- **Model:** {meta['model']}",
        f"- **Date:** {meta['date']}",
        f"- **Commit:** {meta['commit']}",
        f"- **Scenarios:** {len(results)}, {meta['runs']} run(s) each",
        f"- **LLM calls:** {llm_calls}, of which {llm_failures} failed",
        "",
    ]
    if meta["mock"]:
        md += [
            "> These results use a deterministic mock model. They measure the agent's planning, checks and",
            "> recovery logic, not the quality of an LLM.",
            "",
        ]
    elif llm_failures:
        md += [
            f"> {llm_failures} LLM calls failed. The agent falls back to deterministic behaviour when that",
            "> happens, so these results only partly reflect the model.",
            "",
        ]

    def row(name: str, value: float, target: float, higher_is_better: bool = True) -> str:
        ok = value >= target if higher_is_better else value <= target
        return f"| {name} | {'≥' if higher_is_better else '≤'} {target:.0%} | {value:.1%} | {'PASS' if ok else 'FAIL'} |"

    md += [
        "## Metrics",
        "",
        "| Metric | Target | Result | Status |",
        "|---|---|---|---|",
        row("Scenario success", metrics.task_success_rate, 0.85),
        row("Bug detection", metrics.bug_detection_rate, 1.0),
        row("False positives", metrics.false_positive_rate, 0.0, higher_is_better=False),
        row("Self-correction recovery", metrics.self_correction_recovery_rate, 0.8),
        row("Tool failure recovery", metrics.tool_recovery_rate, 0.8),
        row("Evidence coverage", metrics.evidence_coverage, 1.0),
        row("Citation validity", metrics.citation_validity, 1.0),
        row("Budget safety", metrics.budget_safety, 1.0),
        "",
        f"Runs used {metrics.average_step_count:.1f} steps on average, or {metrics.steps_per_test:.2f} per test. "
        "A test takes at least two steps: one to run it and one to check it.",
        "",
        "Bug detection leaves out the budget scenarios, which stop early on purpose. Recovery rates leave out",
        "scenarios with a permanent fault, where the right outcome is an inconclusive test.",
        "",
        "## Scenarios",
        "",
        "| Scenario | Category | Passed | Tests passed / run | Steps | Time | Note |",
        "|---|---|---|---|---|---|---|",
    ]
    for scenario_id, scenario_runs in sorted(results.items()):
        total = len(scenario_runs)
        passed = sum(1 for r in scenario_runs if r.passed_predicates)

        def mean(field: str) -> float:
            return sum(getattr(r, field) for r in scenario_runs) / total

        note = next((r.failed_predicate for r in scenario_runs if r.failed_predicate), "").replace("|", "\\|")
        md.append(
            f"| {scenario_id} | {scenario_runs[0].category} | {passed}/{total} | "
            f"{mean('tests_passed'):.0f} / {mean('tests_run'):.0f} | {mean('steps_used'):.0f} | "
            f"{mean('wall_time_s'):.1f}s | {note} |"
        )
    md.append("")

    traced = [(i, results[i][0].trace) for i in TRACED_SCENARIOS if i in results and results[i][0].trace]
    if traced:
        md += ["## Recorded traces", "", "Excerpts from the decision logs of these runs.", ""]
    for scenario_id, trace in traced:
        md += [
            f"### {scenario_id}: {TRACED_SCENARIOS[scenario_id]}",
            "",
            "| Node | Task | Decision | Reason | Next |",
            "|---|---|---|---|---|",
        ]
        for entry in _trace_excerpt(scenario_id, trace):
            reason = entry["reason"].replace("|", "\\|")
            md.append(
                f"| {entry['node']} | {entry['subtask_id'] or ''} | {entry['decision']} | {reason} | {entry['next_node']} |"
            )
        md.append("")
    return "\n".join(md)


def _current_commit() -> str:
    try:
        def git(*args: str) -> str:
            return subprocess.run(["git", *args], cwd=PROJECT_DIR, capture_output=True, text=True, check=True).stdout
        dirty = git("status", "--porcelain", "--", "app", "eval/*.py", "eval/scenarios", "target_api").strip()
        return git("rev-parse", "--short", "HEAD").strip() + (" with uncommitted changes" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


async def check_llm(factory: Any) -> None:
    """Stop before the benchmark if the model cannot be used. Otherwise only fallbacks would be measured."""
    try:
        await factory().ainvoke("Reply with OK.")
    except Exception as exc:
        raise SystemExit(f"The LLM is not usable: {str(exc)[:300]}\nCheck the API key in .env, or use --mock.")


async def main_async(args: argparse.Namespace) -> int:
    scenarios = load_all_scenarios()
    if args.scenarios:
        wanted = {s.strip() for s in args.scenarios.split(",")}
        unknown = wanted - {s["id"] for s in scenarios}
        if unknown:
            raise SystemExit(f"Unknown scenarios: {', '.join(sorted(unknown))}")
        scenarios = [s for s in scenarios if s["id"] in wanted]

    spec = yaml.safe_load((PROJECT_DIR / "target_api/openapi.yaml").read_text(encoding="utf-8"))
    from target_api.main import app as target_app

    results: Dict[str, List[ScenarioRunResult]] = {}
    llm_factory = MockChatModel if args.mock else get_llm
    if not args.mock:
        await check_llm(llm_factory)
    transport = TimeoutASGITransport(app=target_app)
    # Runs write to a temporary folder, not to the project's own database and reports
    with tempfile.TemporaryDirectory(prefix="agent_eval_") as output_dir:
        db.init_db(os.path.join(output_dir, "app.sqlite"))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for scenario in scenarios:
                for index in range(1, args.runs + 1):
                    result = await run_single_scenario(scenario, llm_factory, client, spec, output_dir)
                    results.setdefault(scenario["id"], []).append(result)
                    verdict = "PASS" if result.passed_predicates else f"FAIL ({result.failed_predicate})"
                    print(
                        f"{scenario['id']} run {index}/{args.runs}: {verdict} | {result.steps_used} steps | "
                        f"{result.llm_failures}/{result.llm_calls} LLM calls failed | {result.wall_time_s}s",
                        flush=True,
                    )

    metrics = compute_metrics([run for scenario_runs in results.values() for run in scenario_runs])
    meta = {
        "model": "deterministic mock" if args.mock else resolve_model_name(),
        "mock": args.mock,
        "date": dt.date.today().isoformat(),
        "commit": _current_commit(),
        "runs": args.runs,
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps({
        "meta": meta,
        "summary": metrics.model_dump(),
        "scenarios": {i: [r.model_dump() for r in scenario_runs] for i, scenario_runs in results.items()},
    }, indent=2), encoding="utf-8")
    (out / "report.md").write_text(render_report_markdown(metrics, results, meta), encoding="utf-8")

    print(f"\nWrote {out / 'results.json'} and {out / 'report.md'}")
    for name, value in metrics.model_dump().items():
        if isinstance(value, float):
            print(f"{name:32} {value:.3f}")
    return 0 if all(r.passed_predicates for scenario_runs in results.values() for r in scenario_runs) else 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3, help="Runs per scenario (default: 3)")
    parser.add_argument("--out", default="eval", help="Folder for results.json and report.md (default: eval)")
    parser.add_argument("--scenarios", help="Comma-separated scenario IDs (default: all)")
    parser.add_argument("--mock", action="store_true", help="Use a deterministic mock model instead of a real LLM")
    raise SystemExit(asyncio.run(main_async(parser.parse_args())))


if __name__ == "__main__":
    main()
