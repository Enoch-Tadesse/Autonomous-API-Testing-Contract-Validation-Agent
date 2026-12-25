from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple
from app.agent.state import Evidence, Finding, SubTask
from app.report.wording import explain
from app.validation.redact import redact_data, redact_string


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _finding_lines(finding: Finding) -> List[str]:
    title, expected, actual = explain(finding)
    lines = [f"### {title}", "", f"`{finding.endpoint}`", "", f"- **Contract:** {expected}", f"- **What happened:** {actual}", ""]
    if finding.repro:
        lines += ["Run this to see it yourself:", "", "```bash", *finding.repro, "```", ""]
    return lines


def _citations(finding: Finding, evidence: Dict[str, Evidence]) -> str:
    cited = [evidence[eid] for eid in finding.evidence_ids if eid in evidence]
    return " ".join(
        f"[call:{ev.call_id}]" if ev.call_id else f"[doc:{ev.source_doc}]" for ev in cited if ev.call_id or ev.source_doc
    )


def render_report_markdown(state: Dict[str, Any]) -> str:
    """Write the report for a person: problems first, bookkeeping last. The JSON report has every detail."""
    budget = state.get("budget") or {}
    budget = budget.model_dump() if hasattr(budget, "model_dump") else budget
    status, stop_reason = state.get("status", "running"), state.get("stop_reason")
    findings: List[Finding] = list((state.get("findings") or {}).values())
    evidence: Dict[str, Evidence] = state.get("tool_evidence") or {}
    tasks: List[SubTask] = list((state.get("plan") or {}).values())
    narrative = state.get("narrative")
    confirmed, suspected, inconclusive = (
        [f for f in findings if f.status == kind] for kind in ("confirmed", "suspected", "inconclusive")
    )
    outcomes = [task.outcome for task in tasks]
    judged = outcomes.count("pass") + outcomes.count("fail")

    lines = [
        "# API test report", "",
        f"**{_count(len(confirmed), 'confirmed problem', 'confirmed problems')}** in `{state.get('base_url', '')}`"
        + (f", and {_count(len(suspected), 'suspected one', 'suspected ones')}" if suspected else "")
        + f". {outcomes.count('pass')} of {_count(judged, 'test', 'tests')} passed.",
        "",
    ]
    if getattr(narrative, "summary", None):
        lines += ["## Summary", "", redact_string(narrative.summary), ""]

    if confirmed:
        lines += ["## Confirmed problems", ""]
        for finding in confirmed:
            lines += _finding_lines(finding)
    if suspected:
        lines += ["## Suspected problems", "", "The contract doesn't settle these, or they happened only once.", ""]
        for finding in suspected:
            lines += _finding_lines(finding)
    if findings and getattr(narrative, "recommendations", None):
        lines += ["## How to fix them", ""]
        lines += [f"- **{redact_string(rec.title)}:** {redact_string(rec.description)}" for rec in narrative.recommendations]
        lines.append("")

    if status == "partial" or stop_reason:
        done = [task for task in tasks if task.status == "completed"]
        left = [task for task in tasks if task.status != "completed"]
        lines += ["## Verified so far", ""]
        lines += [f"- `{t.endpoint}` {t.objective} (outcome: {t.outcome})" for t in done] or ["Nothing was fully verified."]
        lines += ["", "## Unresolved blockers and untested objectives", ""]
        lines += [f"- `{t.endpoint}` {t.objective} (status: {t.status})" for t in left] or ["Nothing is left."]
        lines.append("")

    unresolved: Dict[Tuple[str, str], int] = {}
    for task in tasks:
        if task.outcome == "inconclusive":
            key = (task.endpoint, task.note or "No reason recorded")
            unresolved[key] = unresolved.get(key, 0) + 1
    if unresolved or inconclusive:
        lines += ["## Tests without a verdict", ""]
        lines += [f"- `{endpoint}` {_count(number, 'test', 'tests')}. {note}" for (endpoint, note), number in unresolved.items()]
        lines += [f"- `{finding.endpoint}` {explain(finding).title}. This couldn't be confirmed." for finding in inconclusive]
        lines.append("")

    lines += ["## Coverage", "", "| Endpoint | Tests | Passed | Failed | No verdict | Not run |", "|---|---|---|---|---|---|"]
    coverage: Dict[str, List[Optional[str]]] = {}
    for task in tasks:
        coverage.setdefault(task.endpoint, []).append(task.outcome)
    for endpoint, results in coverage.items():
        counts = [results.count(kind) for kind in ("pass", "fail", "inconclusive")]
        row = [len(results), *counts, len(results) - sum(counts)]
        lines.append(f"| `{endpoint}` | {' | '.join(str(number) for number in row)} |")

    lines += [
        "", "## Run details", "",
        f"- **Run ID:** `{state.get('run_id', 'unknown_run')}`",
        f"- **Status:** {status}" + (f", stopped because of {stop_reason}" if stop_reason else ""),
        f"- **Steps:** {budget.get('steps_used', 0)} of {budget.get('max_steps', 0)}",
        f"- **Tool calls:** {budget.get('tool_calls_used', 0)} of {budget.get('max_tool_calls', 0)}",
        f"- **Times it changed its plan:** {budget.get('replans_used', 0)} of {budget.get('max_replans', 0)}", "",
        "## Evidence", "",
        "These are the calls behind each finding. The JSON report has their full requests and responses.", "",
    ]
    lines += [
        f"- **{explain(finding).title}** in `{finding.endpoint}` ({finding.severity} severity): {_citations(finding, evidence)}"
        for finding in findings
    ] or ["There are no findings to prove."]
    return "\n".join([*lines, ""])


def render_report_json(state: Dict[str, Any]) -> Dict[str, Any]:
    findings_dict: Dict[str, Any] = state.get("findings", {})
    evidence_dict: Dict[str, Any] = state.get("tool_evidence", {})
    plan: Dict[str, Any] = state.get("plan", {})
    budget = state.get("budget", {})
    if hasattr(budget, "model_dump"):
        budget = budget.model_dump()

    return redact_data({
        "run_id": state.get("run_id"),
        "base_url": state.get("base_url"),
        "status": state.get("status"),
        "stop_reason": state.get("stop_reason"),
        "summary": getattr(state.get("narrative"), "summary", None),
        "budget": budget,
        "findings": [
            f.model_dump() if hasattr(f, "model_dump") else f
            for f in findings_dict.values()
        ],
        "claims": [
            c.model_dump() if hasattr(c, "model_dump") else c
            for c in state.get("claims", [])
        ],
        "evidence_index": {
            k: ev.model_dump() if hasattr(ev, "model_dump") else ev
            for k, ev in evidence_dict.items()
        },
        "tasks": {
            k: t.model_dump() if hasattr(t, "model_dump") else t
            for k, t in plan.items()
        },
    })
