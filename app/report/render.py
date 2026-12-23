from __future__ import annotations
import json
from app.validation.redact import redact_data
from typing import Any, Dict, List, Optional
from app.agent.state import Finding, Claim, Evidence, ToolCallRecord, SubTask


def render_report_markdown(state: Dict[str, Any]) -> str:
    run_id = state.get("run_id", "unknown_run")
    status = state.get("status", "running")
    stop_reason = state.get("stop_reason")
    budget = state.get("budget", {})
    if hasattr(budget, "model_dump"):
        budget = budget.model_dump()
    elif not isinstance(budget, dict):
        budget = {}

    findings_dict: Dict[str, Any] = state.get("findings", {})
    findings: List[Finding] = list(findings_dict.values())
    claims: List[Claim] = state.get("claims", [])
    evidence_dict: Dict[str, Any] = state.get("tool_evidence", {})
    plan: Dict[str, Any] = state.get("plan", {})
    tool_calls: List[ToolCallRecord] = state.get("tool_calls", [])

    confirmed = [f for f in findings if f.status == "confirmed"]
    suspected = [f for f in findings if f.status == "suspected"]
    inconclusive = [f for f in findings if f.status == "inconclusive"]

    lines: List[str] = []
    lines.append(f"# Autonomous API Testing & Contract Validation Report")
    lines.append("")
    lines.append(f"**Run ID:** `{run_id}`  ")
    lines.append(f"**Status:** `{status}`  ")
    if stop_reason:
        lines.append(f"**Stop Reason:** `{stop_reason}`  ")
    lines.append("")

    # If partial mode, add Verified so far & Unresolved blockers sections
    if status == "partial" or stop_reason:
        lines.append("## Verified so far")
        completed_tasks = [t for t in plan.values() if getattr(t, "status", "") == "completed"]
        if completed_tasks:
            for t in completed_tasks:
                lines.append(f"- **{getattr(t, 'endpoint', '')}**: {getattr(t, 'objective', '')} (Outcome: {getattr(t, 'outcome', 'pass')})")
        else:
            lines.append("No objectives fully verified before budget cut-off.")
        lines.append("")

        lines.append("## Unresolved blockers and untested objectives")
        blocked_tasks = [t for t in plan.values() if getattr(t, "status", "") != "completed"]
        if blocked_tasks:
            for t in blocked_tasks:
                lines.append(f"- **{getattr(t, 'endpoint', '')}**: {getattr(t, 'objective', '')} (Status: {getattr(t, 'status', 'pending')})")
        else:
            lines.append("No unresolved objectives.")
        lines.append("")

    # 1. Execution Summary Table
    lines.append("## Execution Summary")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Base URL | `{state.get('base_url', '')}` |")
    lines.append(f"| Status | `{status}` |")
    lines.append(f"| Total Sub-Tasks | {len(plan)} |")
    lines.append(f"| Steps Used | {budget.get('steps_used', 0)} |")
    lines.append(f"| Tool Calls Used | {budget.get('tool_calls_used', 0)} |")
    lines.append(f"| Replans Used | {budget.get('replans_used', 0)} |")
    lines.append(f"| Confirmed Defects | {len(confirmed)} |")
    lines.append(f"| Suspected Issues | {len(suspected)} |")
    lines.append(f"| Inconclusive Tests | {sum(1 for t in plan.values() if getattr(t, 'outcome', '') == 'inconclusive')} |")
    lines.append("")

    # Helper for rendering findings
    def render_finding_block(f: Finding) -> List[str]:
        f_lines = [
            f"### [{f.severity.upper()}] {f.classification}: `{f.endpoint}`"
            + (f", parameter `{f.parameter}`" if f.parameter else ""),
            f"- **Finding ID:** `{f.id}`",
            f"- **Expected:** {f.expected}",
            f"- **Actual:** {f.actual}",
            f"- **Basis:** `{f.expectation_basis}`",
        ]
        # Citations
        cites = []
        for eid in f.evidence_ids:
            ev = evidence_dict.get(eid)
            if ev:
                call_id = getattr(ev, "call_id", None)
                source_doc = getattr(ev, "source_doc", None)
                if call_id:
                    cites.append(f"[call:{call_id}]")
                elif source_doc:
                    cites.append(f"[doc:{source_doc}]")
        if cites:
            f_lines.append(f"- **Citations:** {' '.join(cites)}")

        if f.repro:
            f_lines.append("- **Reproduction Steps:**")
            f_lines.append("```bash")
            for r in f.repro:
                f_lines.append(r)
            f_lines.append("```")
        f_lines.append("")
        return f_lines

    # 2. Confirmed Defects
    lines.append("## Confirmed Defects")
    if confirmed:
        for f in confirmed:
            lines.extend(render_finding_block(f))
    else:
        lines.append("No confirmed defects detected.")
        lines.append("")

    # 3. Suspected Issues
    lines.append("## Suspected Issues")
    if suspected:
        for f in suspected:
            lines.extend(render_finding_block(f))
    else:
        lines.append("No suspected issues detected.")
        lines.append("")

    # 4. Inconclusive Tests
    lines.append("## Inconclusive Tests")
    unresolved = [t for t in plan.values() if getattr(t, "outcome", "") == "inconclusive"]
    for f in inconclusive:
        lines.extend(render_finding_block(f))
    for t in unresolved:
        reason = getattr(t, "note", None) or "No reason recorded"
        lines.append(f"- **{getattr(t, 'endpoint', '')}**: {getattr(t, 'objective', '')}. {reason}")
    if unresolved:
        lines.append("")
    if not inconclusive and not unresolved:
        lines.append("No tests inconclusive.")
        lines.append("")

    # 5. Coverage by Endpoint and Category
    lines.append("## Coverage by Endpoint and Category")
    lines.append("| Endpoint | Category | Tests | Passed | Failed | Inconclusive | Not run |")
    lines.append("|---|---|---|---|---|---|---|")
    coverage: Dict[Any, List[str]] = {}
    for t in plan.values():
        key = (getattr(t, "endpoint", ""), getattr(t, "category", ""))
        coverage.setdefault(key, []).append(getattr(t, "outcome", ""))
    for (endpoint, category), outcomes in coverage.items():
        counts = [outcomes.count(o) for o in ("pass", "fail", "inconclusive")]
        row = [len(outcomes), *counts, len(outcomes) - sum(counts)]
        lines.append(f"| `{endpoint}` | {category} | {' | '.join(str(n) for n in row)} |")
    lines.append("")

    # 6. Execution Statistics
    lines.append("## Execution Statistics")
    lines.append(f"- **Steps Used:** {budget.get('steps_used', 0)} / {budget.get('max_steps', 0)}")
    lines.append(f"- **Tool Calls:** {budget.get('tool_calls_used', 0)} / {budget.get('max_tool_calls', 0)}")
    lines.append(f"- **Replans:** {budget.get('replans_used', 0)} / {budget.get('max_replans', 0)}")
    lines.append("")

    # 7. Limitations & Recommendations
    narrative = state.get("narrative")
    lines.append("## Recommendations")
    if narrative and hasattr(narrative, "recommendations") and narrative.recommendations:
        for rec in narrative.recommendations:
            lines.append(f"- **{rec.title}**: {rec.description}")
    else:
        lines.append("- Continue automated contract validation on all endpoints.")
    lines.append("")

    # 8. Evidence Index
    lines.append("## Evidence Index")
    if evidence_dict:
        lines.append("| Evidence ID | Call ID / Source | Tool | Status |")
        lines.append("|---|---|---|---|")
        for eid, ev in evidence_dict.items():
            ref = getattr(ev, "call_id", None)
            if ref:
                ref_str = f"[call:{ref}]"
            elif getattr(ev, "source_doc", None):
                ref_str = f"[doc:{getattr(ev, 'source_doc')}]"
            else:
                ref_str = "N/A"
            lines.append(f"| `{eid}` | {ref_str} | {getattr(ev, 'tool', 'http_request')} | {getattr(ev, 'status', 'ok')} |")
    else:
        lines.append("No evidence records indexed.")
    lines.append("")

    return "\n".join(lines)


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
