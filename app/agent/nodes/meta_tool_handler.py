from __future__ import annotations
import inspect
import time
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

        pending_meta: Optional[MetaAction] = state.get("pending_meta")
        plan: Dict[str, SubTask] = dict(state.get("plan") or {})
        config = state.get("config", {})
        meta_result: Dict[str, Any] = {}
        clarifications: List[Dict[str, Any]] = []  # the reducer appends these to earlier answers
        status = state.get("status", "running")

        selected_tool = state.get("selected_tool")
        tool_args = dict(state.get("tool_args") or {})
        retry_count = dict(state.get("retry_count") or {})

        is_select_tool = (pending_meta and pending_meta.name == "select_tool")
        if not is_select_tool and not pending_meta:
            d_log = state.get("decision_log") or []
            if d_log and "switch_tool" in d_log[-1].decision:
                is_select_tool = True

        if pending_meta and pending_meta.name == "update_plan":
            # Apply plan modifications
            ops = (pending_meta.args or {}).get("ops", [])
            for op in ops:
                op_type = op.get("op")
                task_data = op.get("task")
                if op_type == "add" and task_data:
                    task = SubTask(**task_data) if isinstance(task_data, dict) else task_data
                    plan[task.id] = task
            has_runnable = any(t.status in ("pending", "in_progress") for t in plan.values())
            meta_result = {"next_node": "executor" if has_runnable else "planner"}

        elif is_select_tool:
            curr_tool = state.get("selected_tool", "http_request")
            fallbacks = FALLBACKS.get(curr_tool, [])
            th = state.get("tool_health", {})
            next_tool = next((t for t in fallbacks if not th.get(t, {}).get("disabled", False)), None)
            if next_tool:
                selected_tool = next_tool
                curr_task_id = state.get("current_task_id")
                if curr_task_id:
                    retry_count[f"{curr_task_id}:{next_tool}"] = 0

                # Adapt args for next tool
                if next_tool == "web_search":
                    tool_args = {"query": tool_args.get("query", "api documentation")}
                elif next_tool == "rag_search":
                    tool_args = {"query": tool_args.get("query", "spec requirements")}
                elif next_tool == "read_file":
                    cmd_args = tool_args.get("args", [])
                    cmd = tool_args.get("command", "")
                    target_f = cmd_args[-1] if cmd_args else (cmd[-1] if isinstance(cmd, list) else (cmd if isinstance(cmd, str) and cmd != "cat" else "openapi.yaml"))
                    tool_args = {"file_path": target_f, "path": target_f}
                elif next_tool == "run_python":
                    tool_args = {"code": "print('query fallback')"}
                elif next_tool == "deterministic_generators":
                    tool_args = {}

                meta_result = {
                    "next_node": "executor",
                    "decision": "switch_tool",
                    "reason": f"Switched tool from {curr_tool} to {next_tool} via FALLBACKS",
                }
            else:
                meta_result = {"next_node": "planner"}

        elif pending_meta and pending_meta.name == "request_clarification":
            args = pending_meta.args or {}
            if config.get("interactive", False):
                answer = interrupt({"question": args.get("question", ""), "options": args.get("options", [])})
                clarifications.append({"question": args.get("question"), "answer": answer})
                # Time spent waiting for a person does not count against the run
                if budget.paused_at and budget.started_at > 0:
                    budget.started_at += time.time() - budget.paused_at
                budget.paused_at = None
                meta_result = {
                    "next_node": "planner",
                    "decision": "request_clarification",
                    "reason": f"Clarification received: {answer}",
                }
                status = "running"
            else:
                # Non-interactive: mark current task inconclusive
                curr_task_id = state.get("current_task_id")
                if curr_task_id and curr_task_id in plan:
                    plan[curr_task_id].status = "completed"
                    plan[curr_task_id].outcome = "inconclusive"
                meta_result = {
                    "next_node": "planner",
                    "decision": "request_clarification",
                    "reason": "Non-interactive run: marked task inconclusive",
                }

        elif pending_meta and pending_meta.name == "delegate_test":
            meta_result = {"next_node": "validator"}

        else:
            meta_result = {"next_node": "planner"}

        updated_state = {
            **state,
            "plan": plan,
            "selected_tool": selected_tool,
            "tool_args": tool_args,
            "retry_count": retry_count,
            "budget": budget,
            "pending_meta": None,
            "meta_result": meta_result,
            "clarifications": clarifications,
            "status": status,
        }

        entry = log_decision(updated_state, "meta_tool_handler", decide_after_meta)

        return {
            "plan": plan,
            "selected_tool": selected_tool,
            "tool_args": tool_args,
            "retry_count": retry_count,
            "budget": budget,
            "pending_meta": None,
            "meta_result": meta_result,
            "clarifications": clarifications,
            "status": status,
            "decision_log": [entry],
        }

    return meta_node
