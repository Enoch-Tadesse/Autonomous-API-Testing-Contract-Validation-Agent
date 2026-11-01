from __future__ import annotations
from typing import Optional
from app.agent.state import AgentState, RouteDecision, SubTask
from app.agent.budget import budget_exhausted

FALLBACKS: dict[str, list[str]] = {
    "rag_search": ["web_search"],
    "web_search": ["rag_search"],
    "run_python": ["deterministic_generators"],
    "sys_inspect": ["read_file"],
    "query_results_db": ["run_python"],
    "http_request": [],
}


def _has_runnable_tasks(plan: dict[str, SubTask]) -> bool:
    return any(t.status in ("pending", "in_progress") for t in plan.values())


def _has_pending_tasks(plan: dict[str, SubTask], exclude_id: Optional[str] = None) -> bool:
    return any(t.status == "pending" and t.id != exclude_id for t in plan.values())


def decide_after_planner(state: AgentState) -> RouteDecision:
    # Rule 1: Budget guard
    b_reason = budget_exhausted(state)
    if b_reason:
        return RouteDecision(
            decision="budget_exhausted",
            reason=f"Execution budget exhausted: {b_reason}",
            next_node="synthesizer",
        )

    # Rule 2: Pending meta action
    if state.get("pending_meta") is not None:
        action_name = state["pending_meta"].name
        return RouteDecision(
            decision="handle_meta_action",
            reason=f"Delegating pending meta action '{action_name}' to handler",
            next_node="meta_tool_handler",
        )

    # Rule 3: No tasks with pending or in_progress
    plan = state.get("plan") or {}
    if not _has_runnable_tasks(plan):
        return RouteDecision(
            decision="plan_complete",
            reason="All planned tasks are terminal; proceeding to synthesis",
            next_node="synthesizer",
        )

    # Rule 4: Otherwise, execute next task
    return RouteDecision(
        decision="execute_task",
        reason="Active subtask ready for tool execution",
        next_node="executor",
    )


def decide_after_executor(state: AgentState) -> RouteDecision:
    # Rule 1: Budget guard
    b_reason = budget_exhausted(state)
    if b_reason:
        return RouteDecision(
            decision="budget_exhausted",
            reason=f"Execution budget exhausted: {b_reason}",
            next_node="synthesizer",
        )

    last_exec = state.get("last_exec")
    task_id = state.get("current_task_id") or "unknown"
    tool = state.get("selected_tool") or (last_exec.tool if last_exec else "http_request")
    key = f"{task_id}:{tool}"

    budget = state.get("budget")
    max_retries = budget.max_retries_per_tool if budget else 2
    retry_count = state.get("retry_count", {}).get(key, 0)

    # Rule 2: arg_error and retry_count < max_retries_per_tool
    if last_exec and last_exec.status == "arg_error":
        if retry_count < max_retries:
            return RouteDecision(
                decision="retry_repaired_args",
                reason=f"Argument error on {tool} ({retry_count}/{max_retries} retries used); repairing args",
                next_node="executor",
            )

    # Rule 3: tool failure status with retries exhausted and a fallback exists
    if last_exec and last_exec.status in ("arg_error", "timeout", "tool_error", "empty", "nonzero_exit"):
        has_fallback = bool(FALLBACKS.get(tool, []))
        if retry_count >= max_retries and has_fallback:
            return RouteDecision(
                decision="switch_tool_fallback",
                reason=f"Tool {tool} failed with {last_exec.status} and retries exhausted; switching to fallback",
                next_node="meta_tool_handler",
            )

    # Rule 4: blocked request
    if last_exec and last_exec.status == "blocked":
        return RouteDecision(
            decision="validate_blocked",
            reason="Execution blocked by safety policy; sending to validator",
            next_node="validator",
        )

    # Rule 5: otherwise (including successes or failures without fallback)
    return RouteDecision(
        decision="validate_execution",
        reason="Tool execution completed; proceeding to validation",
        next_node="validator",
    )


def decide_after_validator(state: AgentState) -> RouteDecision:
    # Rule 1: Budget guard
    b_reason = budget_exhausted(state)
    if b_reason:
        return RouteDecision(
            decision="budget_exhausted",
            reason=f"Execution budget exhausted: {b_reason}",
            next_node="synthesizer",
        )

    val = state.get("validation")
    critique = val.critique if val else None
    task_id = state.get("current_task_id")
    tool = state.get("selected_tool", "http_request")
    key = f"{task_id}:{tool}"

    budget = state.get("budget")
    max_retries = budget.max_retries_per_tool if budget else 2
    max_attempts = budget.max_attempts_per_task if budget else 4
    max_replans = budget.max_replans if budget else 5
    replans_used = budget.replans_used if budget else 0

    plan = state.get("plan") or {}
    task = plan.get(task_id) if task_id else None
    attempts = task.attempts if task else 0
    retry_count = state.get("retry_count", {}).get(key, 0)

    # Rule 2: retry_same or adjust_args within retry and attempt limits
    if critique and critique.suggested_action in ("retry_same", "adjust_args"):
        if retry_count < max_retries and attempts < max_attempts:
            return RouteDecision(
                decision="retry_adjusted_args",
                reason=f"Critique suggested {critique.suggested_action}; retry {retry_count + 1} of {max_retries}",
                next_node="executor",
            )

    # Rule 3: switch_tool
    if critique and critique.suggested_action == "switch_tool":
        return RouteDecision(
            decision="switch_tool",
            reason="Validator critique requested alternative tool",
            next_node="meta_tool_handler",
        )

    # Rule 4: clarify
    if critique and critique.suggested_action == "clarify":
        return RouteDecision(
            decision="request_clarification",
            reason="Ambiguous contract requires clarification",
            next_node="meta_tool_handler",
        )

    # Rule 5: replan or dirty plan or open hypothesis lacks follow-up tasks
    hypotheses = state.get("hypotheses") or {}
    open_hyp_needs_tasks = any(h.status == "open" and not h.follow_up_task_ids for h in hypotheses.values())
    needs_replan = (critique and critique.suggested_action == "replan") or state.get("plan_dirty") or open_hyp_needs_tasks

    if needs_replan and replans_used < max_replans:
        return RouteDecision(
            decision="replan",
            reason=f"Replanning requested (replans used: {replans_used}/{max_replans})",
            next_node="planner",
        )

    # Rule 6: task completed/terminal and pending tasks remain
    if _has_pending_tasks(plan, exclude_id=task_id):
        return RouteDecision(
            decision="next_task",
            reason="Task finished; proceeding to next pending task",
            next_node="executor",
        )

    # Rule 7: no pending tasks
    if not _has_pending_tasks(plan, exclude_id=task_id):
        # Also check if any task is still runnable
        if not _has_runnable_tasks(plan):
            return RouteDecision(
                decision="complete_synthesis",
                reason="All tasks in plan reached terminal state; generating report",
                next_node="synthesizer",
            )

    # Rule 8: give_up or attempts exhausted
    if _has_pending_tasks(plan, exclude_id=task_id):
        return RouteDecision(
            decision="task_exhausted_continue",
            reason="Task attempts exhausted; moving to next pending task",
            next_node="executor",
        )

    return RouteDecision(
        decision="all_tasks_exhausted",
        reason="No further runnable tasks remain; moving to synthesis",
        next_node="synthesizer",
    )


def decide_after_meta(state: AgentState) -> RouteDecision:
    # Rule 1: Budget guard
    b_reason = budget_exhausted(state)
    if b_reason:
        return RouteDecision(
            decision="budget_exhausted",
            reason=f"Execution budget exhausted: {b_reason}",
            next_node="synthesizer",
        )

    meta_result = state.get("meta_result")
    if meta_result and isinstance(meta_result, dict):
        target_node = meta_result.get("next_node")
        if target_node in ("planner", "executor", "validator", "synthesizer"):
            return RouteDecision(
                decision="meta_routed",
                reason=f"Meta tool directed transition to {target_node}",
                next_node=target_node,
            )

    return RouteDecision(
        decision="meta_default_planner",
        reason="Meta action concluded; returning to planner",
        next_node="planner",
    )
