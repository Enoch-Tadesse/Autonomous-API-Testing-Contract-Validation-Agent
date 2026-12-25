from __future__ import annotations
import inspect
import logging
import time
from typing import Any, Callable, Dict, List, Optional
from pydantic import ValidationError
from app.agent.state import AgentState, SubTask, Budget, MetaAction
from app.agent.budget import budgeted
from app.agent.decisions import log_decision
from app.agent.invocation import build_tool_args
from app.agent.planning import (
    apply_document_limit,
    conflict_finding,
    disputed_tasks,
    follow_up_tasks,
    postman_tasks,
    skip_untestable,
)
from app.agent.routers import decide_after_planner
from app.report.builder import PlannerOutput
from app.spec.conflicts import ContractConflict, find_document_conflicts, find_source_conflicts
from app.spec.parser import parse_openapi
from app.tools.generators import generate_subtasks
from app.validation.redact import redact_data

logger = logging.getLogger(__name__)


def make_planner(llm_factory: Callable[[], Any]):
    @budgeted(node_name="planner")
    async def planner_node(state: AgentState) -> Dict[str, Any]:
        plan: Dict[str, SubTask] = dict(state.get("plan") or {})
        budget: Budget = state.get("budget")
        if not budget:
            budget = Budget(max_steps=50, max_tool_calls=50, max_replans=5, max_wall_clock_s=60)
        
        pending_meta = state.get("pending_meta")
        plan_dirty = state.get("plan_dirty", False)
        config = state.get("config") or {}
        is_interactive = config.get("interactive", False)
        auth_token = config.get("auth_token")
        base_url = state.get("base_url", "http://testserver")
        conflicts = {cid: ContractConflict(**c) for cid, c in (state.get("conflicts") or {}).items()}
        new_findings: Dict[str, Any] = {}
        new_evidence: Dict[str, Any] = {}

        # 1. First visit or empty plan: build subtasks from spec
        if not plan and state.get("spec"):
            endpoints = parse_openapi(state["spec"])
            generated = generate_subtasks(endpoints, auth_token)
            generated += postman_tasks(state.get("postman"), endpoints, generated, auth_token)
            generated += list(state.get("seed_tasks") or [])
            skip_untestable(generated, config.get("allow_mutating", False), auth_token, endpoints)
            for t in generated:
                plan[t.id] = t

            # Compare the spec with the other sources of truth that were supplied
            found = find_document_conflicts(endpoints, state.get("doc_text"))
            found += find_source_conflicts(endpoints, state.get("source_path"))
            for conflict in found:
                conflicts[conflict.id] = conflict
                needs_answer = conflict.kind == "document" and is_interactive
                if needs_answer:
                    continue
                conflict.resolution = "unresolved"
                finding, evidence = conflict_finding(conflict, base_url)
                new_findings[finding.id] = finding
                new_evidence[evidence.evidence_id] = evidence
                if conflict.kind == "document":
                    for task in disputed_tasks(plan, conflict):
                        task.status = "completed"
                        task.outcome = "inconclusive"
                        task.note = f"Sources disagree on this limit: {finding.expected}; {finding.actual}"

            # Call LLM for prioritization and semantic cases
            try:
                llm = llm_factory()
                structured = llm.with_structured_output(PlannerOutput)
                from app.agent.prompts import PLANNER_PRIORITIZATION_PROMPT
                runnable = {tid: t for tid, t in plan.items() if t.status == "pending"}
                summaries = "\n".join(f"- {tid} [{t.category}] {t.endpoint}: {t.objective}" for tid, t in runnable.items())
                prompt = PLANNER_PRIORITIZATION_PROMPT.format(
                    base_url=base_url,
                    task_count=len(runnable),
                    task_summaries=summaries,
                )
                if inspect.iscoroutinefunction(getattr(structured, "ainvoke", None)):
                    planner_out: PlannerOutput = await structured.ainvoke(prompt)
                else:
                    planner_out: PlannerOutput = structured.invoke(prompt)

                if planner_out and planner_out.tasks_order:
                    # Reorder tasks in plan dict according to tasks_order
                    ordered_plan: Dict[str, SubTask] = {}
                    for tid in planner_out.tasks_order:
                        if tid in plan:
                            ordered_plan[tid] = plan[tid]
                    # Append any tasks not explicitly in tasks_order
                    for tid, t in plan.items():
                        if tid not in ordered_plan:
                            ordered_plan[tid] = t
                    plan = ordered_plan

                if planner_out and planner_out.meta_actions:
                    action = planner_out.meta_actions[0]
                    try:
                        pending_meta = action if isinstance(action, MetaAction) else MetaAction.model_validate(action)
                    except ValidationError:
                        logger.warning("Ignoring malformed meta action from the model: %r", action)
            except Exception as exc:
                logger.warning("LLM prioritization failed, keeping deterministic order: %s", exc)

        elif plan_dirty:
            # Replan triggered by validator or meta
            budget.replans_used += 1
            plan_dirty = False

            # Check open hypotheses for follow-up boundary tasks
            hypotheses = dict(state.get("hypotheses") or {})
            for hyp_id, hyp in hypotheses.items():
                if hyp.status == "open":
                    if hyp.follow_up_task_ids:
                        continue
                    origin = plan.get(hyp_id.removeprefix("hyp_"))
                    endpoints = parse_openapi(state["spec"]) if state.get("spec") else []
                    follow_ups = follow_up_tasks(hyp_id, origin, endpoints)
                    for task in follow_ups:
                        plan.setdefault(task.id, task)
                    hyp.follow_up_task_ids = [task.id for task in follow_ups]
                    if not follow_ups:
                        hyp.status = "refuted"

        # Apply answers to the conflicts they were given for, then ask about the next open one
        if is_interactive and conflicts:
            answers = {c.get("question"): c.get("answer") for c in state.get("clarifications") or []}
            for conflict in conflicts.values():
                if conflict.kind == "document" and conflict.resolution == "open" and conflict.question in answers:
                    conflict.resolve(answers[conflict.question])
                    if conflict.resolution == "document":
                        apply_document_limit(plan, conflict, parse_openapi(state["spec"]))
            unanswered = next((c for c in conflicts.values() if c.resolution == "open"), None)
            if unanswered and not pending_meta:
                pending_meta = MetaAction(
                    name="request_clarification",
                    args={"question": unanswered.question, "options": unanswered.options},
                )

        # 2. Select next task
        current_task_id = state.get("current_task_id")
        current_task = plan.get(current_task_id) if current_task_id else None

        # If no current task or current task is done, select the next pending task
        if not current_task or current_task.status in ("completed", "failed"):
            next_task = next((t for t in plan.values() if t.status == "pending"), None)
            if next_task:
                next_task.status = "in_progress"
                current_task = next_task
                current_task_id = next_task.id
            else:
                current_task_id = None
                current_task = None

        selected_tool = None
        tool_args: Dict[str, Any] = {}

        if current_task:
            selected_tool = current_task.primary_tool or "http_request"
            tool_health = state.get("tool_health", {})
            if tool_health.get(selected_tool, {}).get("disabled", False):
                from app.tools.registry import FALLBACKS
                fallbacks = FALLBACKS.get(selected_tool, [])
                next_tool = next((t for t in fallbacks if not tool_health.get(t, {}).get("disabled", False)), None)
                if next_tool:
                    selected_tool = next_tool
                else:
                    current_task.status = "completed"
                    current_task.outcome = "inconclusive"
                    next_task = next((t for t in plan.values() if t.status == "pending" and t.id != current_task.id), None)
                    if next_task:
                        next_task.status = "in_progress"
                        current_task = next_task
                        current_task_id = next_task.id
                        selected_tool = next_task.primary_tool or "http_request"
                    else:
                        current_task = None
                        current_task_id = None
                        selected_tool = None
            if current_task:
                tool_args = build_tool_args(current_task, base_url)

        status = state.get("status", "running")
        if pending_meta and pending_meta.name == "request_clarification" and is_interactive:
            status = "awaiting_input"
            budget.paused_at = time.time()

        updated_state = {
            **state,
            "plan": plan,
            "current_task_id": current_task_id,
            "selected_tool": selected_tool,
            "tool_args": tool_args,
            "plan_dirty": plan_dirty,
            "budget": budget,
            "pending_meta": pending_meta,
            "status": status,
        }

        entry = log_decision(updated_state, "planner", decide_after_planner)

        run_id = state.get("run_id")
        if run_id:
            db_path = config.get("db_path", "data/app.sqlite")
            import json
            from app import db
            try:
                db.save_run(
                    run_id=run_id,
                    status=status,
                    created_at=state.get("created_at") or time.time(),
                    config_json=json.dumps(redact_data(config)),
                    stop_reason=state.get("stop_reason"),
                    db_path=db_path,
                )
            except Exception:
                pass

        return {
            "plan": plan,
            "current_task_id": current_task_id,
            "selected_tool": selected_tool,
            "tool_args": tool_args,
            "plan_dirty": plan_dirty,
            "budget": budget,
            "pending_meta": pending_meta,
            "conflicts": {cid: c.model_dump() for cid, c in conflicts.items()},
            "findings": new_findings,
            "tool_evidence": new_evidence,
            "status": status,
            "decision_log": [entry],
        }

    return planner_node
