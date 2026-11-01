from __future__ import annotations
import inspect
from typing import Any, Callable, Dict, List, Optional
from langgraph.types import interrupt

from app.agent.state import AgentState, Budget, SubTask, MetaAction
from app.agent.budget import budgeted
from app.agent.decisions import log_decision
from app.agent.routers import decide_after_meta
from app.tools.registry import FALLBACKS


def make_meta_tool_handler(llm_factory: Callable[[], Any]):
    @budgeted(node_name="meta_tool_handler")
    async def meta_node(state: AgentState) -> Dict[str, Any]:
        budget: Budget = state.get("budget")
        if not budget:
            budget = Budget(max_steps=50, max_tool_calls=50, max_replans=5, max_wall_clock_s=60)
        budget.steps_used += 1

        pending_meta: Optional[MetaAction] = state.get("pending_meta")
        plan: Dict[str, SubTask] = dict(state.get("plan") or {})
        config = state.get("config", {})
        meta_result: Dict[str, Any] = {}
        clarifications = list(state.get("clarifications") or [])
        status = state.get("status", "running")

        if pending_meta:
            action_name = pending_meta.name
            args = pending_meta.args or {}

            if action_name == "update_plan":
                # Apply plan modifications
                ops = args.get("ops", [])
                for op in ops:
                    op_type = op.get("op")
                    task_data = op.get("task")
                    if op_type == "add" and task_data:
                        task = SubTask(**task_data) if isinstance(task_data, dict) else task_data
                        plan[task.id] = task
                has_runnable = any(t.status in ("pending", "in_progress") for t in plan.values())
                meta_result = {"next_node": "executor" if has_runnable else "planner"}

            elif action_name == "select_tool":
                curr_tool = state.get("selected_tool", "http_request")
                fallbacks = FALLBACKS.get(curr_tool, [])
                th = state.get("tool_health", {})
                next_tool = next((t for t in fallbacks if not th.get(t, {}).get("disabled", False)), None)
                if next_tool:
                    meta_result = {"next_node": "executor", "selected_tool": next_tool}
                else:
                    meta_result = {"next_node": "planner"}

            elif action_name == "request_clarification":
                if config.get("interactive", False):
                    answer = interrupt({"question": args.get("question", ""), "options": args.get("options", [])})
                    clarifications.append({"question": args.get("question"), "answer": answer})
                    meta_result = {"next_node": "planner"}
                else:
                    # Non-interactive: mark current task inconclusive
                    curr_task_id = state.get("current_task_id")
                    if curr_task_id and curr_task_id in plan:
                        plan[curr_task_id].status = "completed"
                        plan[curr_task_id].outcome = "inconclusive"
                    meta_result = {"next_node": "planner"}

            elif action_name == "delegate_test":
                meta_result = {"next_node": "validator"}

            else:
                meta_result = {"next_node": "planner"}

        else:
            meta_result = {"next_node": "planner"}

        updated_state = {
            **state,
            "plan": plan,
            "budget": budget,
            "pending_meta": None,
            "meta_result": meta_result,
            "clarifications": clarifications,
            "status": status,
        }

        entry = log_decision(updated_state, "meta_tool_handler", decide_after_meta)

        return {
            "plan": plan,
            "budget": budget,
            "pending_meta": None,
            "meta_result": meta_result,
            "clarifications": clarifications,
            "status": status,
            "decision_log": [entry],
        }

    return meta_node
