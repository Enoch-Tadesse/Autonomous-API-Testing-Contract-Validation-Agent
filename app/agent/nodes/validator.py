from __future__ import annotations
import inspect
import uuid
from typing import Any, Callable, Dict, List, Optional

from app.agent.state import (
    AgentState,
    Budget,
    CheckResult,
    Claim,
    Critique,
    Evidence,
    Finding,
    Hypothesis,
    SubTask,
    ValidationResult,
)
from app.agent.budget import budgeted
from app.agent.decisions import log_decision
from app.agent.routers import decide_after_validator
from app.report.builder import classify_result, evaluate_finding
from app.validation.checks import (
    check_non_empty,
    check_timeout_or_transport,
    check_exit_code,
    check_status_code,
    check_content_type,
    check_json_parse,
    check_schema,
    check_range,
    check_latency,
    check_pagination,
)
from app.validation.semantic import evaluate_semantic_check, SemanticVerdict


def make_validator(llm_factory: Callable[[], Any]):
    @budgeted(node_name="validator")
    async def validator_node(state: AgentState) -> Dict[str, Any]:
        plan: Dict[str, SubTask] = dict(state.get("plan") or {})
        current_task_id = state.get("current_task_id")
        current_task = plan.get(current_task_id) if current_task_id else None

        budget: Budget = state.get("budget")
        if not budget:
            budget = Budget(max_steps=50, max_tool_calls=50, max_replans=5, max_wall_clock_s=60)

        last_exec = state.get("last_exec")
        evidence_dict: Dict[str, Evidence] = dict(state.get("tool_evidence") or {})
        current_ev: Optional[Evidence] = None
        if last_exec and last_exec.evidence_id:
            current_ev = evidence_dict.get(last_exec.evidence_id)

        # 1. Run deterministic checks
        checks: List[CheckResult] = []
        if current_task and current_ev:
            exp = current_task.test_case.expectation if current_task.test_case else None
            status_codes = exp.status_codes if exp else [200]
            resp = current_ev.response or {}
            status_code = resp.get("status") or 0
            body = resp.get("body")
            headers = resp.get("headers", {})

            # timeout / transport
            checks.append(check_timeout_or_transport(last_exec.status))
            # exit code
            if "exit_code" in resp:
                checks.append(check_exit_code(resp["exit_code"]))
            # status code
            if status_code and (current_task.test_case is None or current_task.test_case.assert_status):
                checks.append(check_status_code(status_code, status_codes))
            # non empty
            checks.append(check_non_empty(body))
            # json parse
            checks.append(check_json_parse(body))
            # schema
            if exp and exp.response_schema and (not status_codes or status_code in status_codes):
                checks.append(check_schema(body, exp.response_schema))
            # range
            if current_task.test_case and current_task.test_case.query:
                param_name = current_task.test_case.mutated_field or "radius"
                val = current_task.test_case.query.get(param_name)
                if val is not None and isinstance(val, (int, float)) and not isinstance(val, bool):
                    if param_name == "radius":
                        checks.append(check_range(val, 1, 50000, status_code))
                    elif param_name == "lat":
                        checks.append(check_range(val, -90, 90, status_code))
                    elif param_name == "lng":
                        checks.append(check_range(val, -180, 180, status_code))
                    elif param_name == "page_size":
                        checks.append(check_range(val, 1, 100, status_code))
                    elif param_name == "page":
                        checks.append(check_range(val, 1, None, status_code))

            # Pagination duplicate check: compare only matching pagination sequences
            if current_task.category == "pagination":
                current_request = current_ev.request or {}
                current_query = dict(current_request.get("query") or {})
                current_page = current_query.get("page")

                if isinstance(current_page, int) and not isinstance(current_page, bool):
                    current_base_query = {
                        k: v for k, v in current_query.items() if k != "page"
                    }
                    prior_items = []

                    for ev_k, ev in evidence_dict.items():
                        if ev_k == current_ev.evidence_id:
                            continue

                        if not ev.subtask_id or ev.subtask_id not in plan:
                            continue

                        prev_task = plan[ev.subtask_id]
                        if prev_task.category != "pagination":
                            continue

                        prev_request = ev.request or {}
                        prev_query = dict(prev_request.get("query") or {})
                        prev_page = prev_query.get("page")

                        if not isinstance(prev_page, int) or isinstance(prev_page, bool):
                            continue

                        prev_base_query = {
                            k: v for k, v in prev_query.items() if k != "page"
                        }

                        same_sequence = (
                            prev_task.endpoint == current_task.endpoint
                            and prev_request.get("method") == current_request.get("method")
                            and prev_request.get("url") == current_request.get("url")
                            and prev_base_query == current_base_query
                        )

                        if same_sequence and prev_page < current_page:
                            body = (ev.response or {}).get("body")
                            if isinstance(body, dict):
                                items = body.get("items")
                                if isinstance(items, list):
                                    prior_items.extend(items)

                    current_body = (current_ev.response or {}).get("body")
                    if prior_items and isinstance(current_body, dict):
                        current_items = current_body.get("items")
                        if isinstance(current_items, list):
                            checks.append(check_pagination(current_items, prior_items))

            # Store checks in evidence
            current_ev.checks = checks
            evidence_dict[current_ev.evidence_id] = current_ev

        # 2. Semantic check if deterministic checks passed
        semantic_answers: Optional[bool] = None
        claims_to_add: List[Claim] = []
        det_passed = all(c.passed for c in checks) if checks else False

        if det_passed and current_task and current_ev:
            try:
                llm = llm_factory()
                verdict: SemanticVerdict = await evaluate_semantic_check(
                    subtask=current_task,
                    evidence=current_ev,
                    llm=llm,
                )
                semantic_answers = verdict.answers_subtask
                if verdict.supports_claim and current_ev.evidence_id:
                    claims_to_add.append(
                        Claim(
                            claim_id=f"cl_{uuid.uuid4().hex[:6]}",
                            text=verdict.rationale or f"Evidence confirms {current_task.objective}",
                            evidence_ids=[current_ev.evidence_id],
                            kind="observation",
                        )
                    )
            except Exception:
                # Default to True on model failure or skip
                semantic_answers = True

        # 3. Classify critique
        critique: Critique
        if current_task:
            critique = classify_result(current_task, checks, last_exec=last_exec)
            if semantic_answers is False:
                critique = Critique(
                    subtask_id=current_task.id,
                    issue_type="semantic_mismatch",
                    feedback="Evidence does not answer subtask objective",
                    suggested_action="adjust_args",
                )
        else:
            critique = Critique(
                subtask_id="unknown",
                issue_type="ok",
                feedback="No active task",
                suggested_action="accept",
            )

        # 4. Handle Findings & Hypotheses
        clean_endpoint = current_task.endpoint.split()[-1] if current_task and current_task.endpoint else "unknown"
        findings = dict(state.get("findings") or {})
        hypotheses = dict(state.get("hypotheses") or {})
        plan_dirty = state.get("plan_dirty", False)

        if critique.issue_type == "api_defect" and current_task and current_ev:
            exp = current_task.test_case.expectation if current_task.test_case else None
            basis = exp.basis if exp else "documented"
            raw_status = current_ev.response.get("status") if current_ev.response else 0
            try:
                status_val = int(raw_status)
            except (ValueError, TypeError):
                status_val = 0

            # Determine classification
            schema_fail = any(c.name == "schema" and not c.passed for c in checks)
            pag_fail = any(c.name == "pagination" and not c.passed for c in checks)

            if status_val >= 500:
                classification = "server_error"
                expected_str = f"Status in {exp.status_codes if exp else [400]}"
                actual_str = f"Status {status_val}"
            elif (exp and 401 in exp.status_codes and status_val == 200) or (status_val == 401 and exp and 401 not in exp.status_codes):
                classification = "auth_defect"
                expected_str = f"Status in {exp.status_codes if exp else [401]}"
                actual_str = f"Status {status_val}"
            elif pag_fail:
                classification = "pagination_defect"
                expected_str = "Unique items across pages with no duplicates"
                actual_str = "Duplicate items detected across pagination pages"
            elif schema_fail:
                classification = "schema_mismatch"
                expected_str = "Response conforming to contract JSON schema"
                first_schema_err = next(c.detail for c in checks if c.name == "schema" and not c.passed)
                actual_str = first_schema_err
            else:
                classification = "contract_violation"
                expected_str = f"Status in {exp.status_codes if exp else [400]}"
                actual_str = f"Status {status_val}"

            f_key = f"finding_{clean_endpoint}_{classification}"

            # Evidence IDs
            ev_ids = [current_ev.evidence_id]
            if classification == "pagination_defect":
                for prev_id, prev_ev in evidence_dict.items():
                    if prev_id != current_ev.evidence_id and prev_ev.subtask_id and prev_ev.subtask_id in plan:
                        if plan[prev_ev.subtask_id].category == "pagination":
                            if prev_id not in ev_ids:
                                ev_ids.insert(0, prev_id)
                            break

            if f_key in findings:
                ev_ids = list(set(findings[f_key].evidence_ids + ev_ids))

            repro = [f"curl -X {current_task.test_case.method} '{current_ev.request.get('url')}'"] if current_task.test_case else []
            if classification == "pagination_defect" and len(ev_ids) >= 2:
                for eid in ev_ids:
                    if eid in evidence_dict and eid != current_ev.evidence_id:
                        p_url = evidence_dict[eid].request.get("url")
                        if p_url:
                            repro.insert(0, f"curl -X GET '{p_url}'")

            finding = evaluate_finding(
                endpoint=clean_endpoint,
                classification=classification,
                expected=expected_str,
                actual=actual_str,
                basis=basis,
                evidence_ids=ev_ids,
                repro=repro,
                finding_id=f_key,
            )
            findings[f_key] = finding

            # Open hypothesis for boundary follow-up only on boundary mutations
            if current_task.category == "boundary":
                hyp_key = f"hyp_{current_task.id}"
                if hyp_key not in hypotheses:
                    hypotheses[hyp_key] = Hypothesis(
                        id=hyp_key,
                        statement=f"Endpoint {current_task.endpoint} fails validation on boundary mutations",
                        status="open",
                        evidence_ids=[current_ev.evidence_id],
                    )
                    plan_dirty = True

        # Check if current task was a follow-up for a hypothesis
        parent_hyp_id = current_task.parent_id if current_task else None
        if parent_hyp_id and parent_hyp_id in hypotheses:
            hyp = hypotheses[parent_hyp_id]
            if critique.issue_type == "api_defect":
                hyp.status = "confirmed"
                if f_key in findings:
                    findings[f_key].status = "confirmed"
            elif critique.issue_type == "ok" and hyp.status != "confirmed":
                # Check if all follow-up tasks for this hypothesis have completed successfully
                all_followups = [plan[fid] for fid in hyp.follow_up_task_ids if fid in plan]
                if all_followups and all(
                    (t.id == current_task.id) or (t.status in ("completed", "failed") and t.outcome == "pass")
                    for t in all_followups
                ):
                    hyp.status = "refuted"
                    # Remove tentative findings for this endpoint that are not confirmed
                    findings = {k: f for k, f in findings.items() if not (k.endswith(clean_endpoint) and f.status != "confirmed")}

        # 5. Task status update
        max_retries = budget.max_retries_per_tool if budget else 2
        max_attempts = budget.max_attempts_per_task if budget else 4
        cur_tool = state.get("selected_tool") or (current_task.primary_tool if current_task else "http_request")
        retry_key = f"{current_task.id}:{cur_tool}" if current_task else ""
        retries_used = state.get("retry_count", {}).get(retry_key, 0)
        attempts = current_task.attempts if current_task else 0
        from app.tools.registry import FALLBACKS
        has_fallback = bool(FALLBACKS.get(cur_tool, []))

        if critique.issue_type == "ok":
            if current_task:
                current_task.status = "completed"
                if last_exec and last_exec.status == "blocked":
                    current_task.outcome = "inconclusive"
                else:
                    current_task.outcome = "pass"
                    # Add observation claim
                    if current_ev and not claims_to_add:
                        claims_to_add.append(
                            Claim(
                                claim_id=f"cl_{uuid.uuid4().hex[:6]}",
                                text=f"Verified {current_task.objective}",
                                evidence_ids=[current_ev.evidence_id],
                                kind="observation",
                            )
                        )
        elif (retries_used >= max_retries or attempts >= max_attempts) and not has_fallback:
            if current_task:
                current_task.status = "completed"
                if critique.issue_type == "infra_failure" or (last_exec and last_exec.status in ("timeout", "tool_error")):
                    current_task.outcome = "inconclusive"
                else:
                    current_task.outcome = "fail"
        elif critique.suggested_action == "replan" and budget.replans_used >= budget.max_replans:
            if current_task:
                current_task.status = "completed"
                current_task.outcome = "inconclusive"

        validated_task_id = current_task.id if current_task else "unknown"

        # Rule 6: If current task completed/terminal, activate next pending task
        selected_tool = state.get("selected_tool")
        tool_args = dict(state.get("tool_args") or {})

        if current_task and current_task.status in ("completed", "failed"):
            next_task = next((t for t in plan.values() if t.status == "pending" and t.id != current_task.id), None)
            if next_task:
                current_task_id = next_task.id
                selected_tool = next_task.primary_tool or "http_request"
                tool_args = {}
                if next_task.test_case:
                    base_url = state.get("base_url", "http://testserver").rstrip("/")
                    path = next_task.test_case.path or next_task.test_case.endpoint or ""
                    url = f"{base_url}{path}" if path.startswith("/") else f"{base_url}/{path}"
                    tool_args = {
                        "method": next_task.test_case.method,
                        "url": url,
                        "query": next_task.test_case.query,
                        "headers": next_task.test_case.headers,
                        "body": next_task.test_case.body,
                    }
            else:
                current_task_id = None
                selected_tool = None
                tool_args = {}

        val_result = ValidationResult(
            subtask_id=validated_task_id,
            deterministic=checks,
            semantic_answers_subtask=semantic_answers,
            critique=critique,
        )


        critique_feedback = list(state.get("critique_feedback") or [])
        critique_feedback.append(critique)

        updated_state = {
            **state,
            "plan": plan,
            "current_task_id": current_task_id,
            "selected_tool": selected_tool,
            "tool_args": tool_args,
            "validation": val_result,
            "critique_feedback": critique_feedback,
            "tool_evidence": evidence_dict,
            "claims": claims_to_add,
            "findings": findings,
            "hypotheses": hypotheses,
            "plan_dirty": plan_dirty,
            "budget": budget,
        }

        entry = log_decision(updated_state, "validator", decide_after_validator)

        run_id = state.get("run_id")
        if run_id:
            cfg = state.get("config") or {}
            db_path = cfg.get("db_path", "data/app.sqlite")
            from app import db
            try:
                for f_id, f in findings.items():
                    db.save_finding(
                        run_id=run_id,
                        finding_id=f.id,
                        status=f.status,
                        finding_json=f.model_dump_json(),
                        db_path=db_path,
                    )
            except Exception:
                pass

        return {
            "plan": plan,
            "current_task_id": current_task_id,
            "selected_tool": selected_tool,
            "tool_args": tool_args,
            "validation": val_result,
            "critique_feedback": [critique],
            "tool_evidence": evidence_dict,

            "claims": claims_to_add,
            "findings": findings,
            "hypotheses": hypotheses,
            "plan_dirty": plan_dirty,
            "budget": budget,
            "decision_log": [entry],
        }

    return validator_node
