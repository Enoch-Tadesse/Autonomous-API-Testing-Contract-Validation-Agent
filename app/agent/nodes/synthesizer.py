from __future__ import annotations
import inspect
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app.agent.state import AgentState, Claim, RouteDecision
from app.agent.budget import budget_exhausted
from app.agent.decisions import log_decision
from app.report.builder import ReportNarrative, RecommendationItem
from app.report.citations import validate_citations
from app.report.render import render_report_markdown, render_report_json
from app.validation.redact import redact_data


logger = logging.getLogger(__name__)


def make_synthesizer(llm_factory: Callable[[], Any]):
    async def synthesizer_node(state: AgentState) -> Dict[str, Any]:
        b_exhausted = budget_exhausted(state)
        stop_reason = b_exhausted or state.get("stop_reason")
        is_partial = bool(stop_reason)
        final_status = "partial" if is_partial else "complete"

        claims = list(state.get("claims") or [])
        evidence_dict = dict(state.get("tool_evidence") or {})
        tool_calls = list(state.get("tool_calls") or [])

        # Validate citations
        valid_claims, unsupported = validate_citations(claims, evidence_dict, tool_calls)

        # Generate narrative via LLM
        narrative: Optional[ReportNarrative] = None
        try:
            llm = llm_factory()
            structured = llm.with_structured_output(ReportNarrative)
            from app.agent.prompts import SYNTHESIZER_PROMPT
            findings = dict(state.get("findings") or {})
            confirmed_cnt = sum(1 for f in findings.values() if f.status == "confirmed")
            suspected_cnt = sum(1 for f in findings.values() if f.status == "suspected")
            findings_text = "\n".join(f"- [{f.status}] {f.classification} on {f.endpoint}: expected {f.expected}, got {f.actual}" for f in list(findings.values())[:10])
            evidence_text = f"Collected {len(evidence_dict)} evidence records across {len(tool_calls)} tool calls."
            prompt = SYNTHESIZER_PROMPT.format(
                run_id=state.get("run_id", "run_synth"),
                findings_count=len(findings),
                confirmed_count=confirmed_cnt,
                suspected_count=suspected_cnt,
                claims_count=len(claims),
                findings_text=findings_text or "No findings detected.",
                evidence_text=evidence_text,
            )
            if inspect.iscoroutinefunction(getattr(structured, "ainvoke", None)):
                narrative = await structured.ainvoke(prompt)
            else:
                narrative = structured.invoke(prompt)
        except Exception as exc:
            logger.warning("LLM narrative failed, using the default summary: %s", exc)

        if not narrative:
            narrative = ReportNarrative(
                summary="Validation completed with automated findings and evidence.",
                recommendations=[
                    RecommendationItem(
                        title="Continuous Validation",
                        description="Enforce schema validation and boundary checks on CI/CD pipelines.",
                    )
                ]
            )

        state_for_render = {
            **state,
            "status": final_status,
            "stop_reason": stop_reason,
            "claims": valid_claims,
            "narrative": narrative,
        }

        # Log the last decision before the run is marked as finished, so that followers see it
        def _decide_synth(s):
            return RouteDecision(
                decision="synthesize_report",
                reason="Rendered cited validation report and concluded run",
                next_node="synthesizer",
            )

        entry = log_decision(state_for_render, "synthesizer", _decide_synth)

        # Render report files
        report_md = render_report_markdown(state_for_render)
        report_js = render_report_json(state_for_render)

        run_id = state.get("run_id", "run_default")
        run_config = state.get("config") or {}
        reports_dir = Path(run_config.get("reports_dir") or os.environ.get("REPORTS_DIR", "data/reports"))
        reports_dir.mkdir(parents=True, exist_ok=True)

        md_path = reports_dir / f"{run_id}.md"
        js_path = reports_dir / f"{run_id}.json"

        md_path.write_text(report_md, encoding="utf-8")
        js_path.write_text(json.dumps(report_js, indent=2, default=str), encoding="utf-8")

        # Persist to database
        if run_id:
            cfg = state.get("config") or {}
            db_path = cfg.get("db_path", "data/app.sqlite")
            import time
            from app import db
            try:
                db.save_report(run_id, report_md, json.dumps(report_js), db_path=db_path)
                db.save_run(
                    run_id=run_id,
                    status=final_status,
                    created_at=state.get("created_at") or time.time(),
                    config_json=json.dumps(redact_data(cfg)),
                    stop_reason=stop_reason,
                    db_path=db_path,
                )
            except Exception as exc:
                logger.warning("Could not save the report of %s: %s", run_id, exc)

        return {
            "claims": valid_claims,
            "status": final_status,
            "stop_reason": stop_reason,
            "decision_log": [entry],
        }

    return synthesizer_node
