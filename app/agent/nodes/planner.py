from __future__ import annotations
import inspect
from typing import Any, Callable, Dict, List, Optional
from app.agent.state import AgentState, SubTask, TestCase, Expectation, Budget
from app.agent.budget import budgeted
from app.agent.decisions import log_decision
from app.agent.routers import decide_after_planner
from app.report.builder import PlannerOutput
from app.spec.parser import parse_openapi
from app.tools.generators import generate_subtasks


def make_planner(llm_factory: Callable[[], Any]):
    @budgeted(node_name="planner")
    async def planner_node(state: AgentState) -> Dict[str, Any]:
        plan: Dict[str, SubTask] = dict(state.get("plan") or {})
        budget: Budget = state.get("budget")
        if not budget:
            budget = Budget(max_steps=50, max_tool_calls=50, max_replans=5, max_wall_clock_s=60)
        
        pending_meta = state.get("pending_meta")
        plan_dirty = state.get("plan_dirty", False)

        # 1. First visit or empty plan: build subtasks from spec
        if not plan and state.get("spec"):
            endpoints = parse_openapi(state["spec"])
            generated = generate_subtasks(endpoints)
            for t in generated:
                plan[t.id] = t

            # Call LLM for prioritization and semantic cases
            try:
                llm = llm_factory()
                structured = llm.with_structured_output(PlannerOutput)
                from app.agent.prompts import PLANNER_PRIORITIZATION_PROMPT
                summaries = "\n".join(f"- {tid} [{t.category}]: {t.objective}" for tid, t in plan.items())
                prompt = PLANNER_PRIORITIZATION_PROMPT.format(
                    base_url=state.get("base_url", "http://localhost"),
                    task_count=len(plan),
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
                    pending_meta = planner_out.meta_actions[0]
            except Exception:
                # LLM call fallback: keep deterministic order
                pass

        elif plan_dirty:
            # Replan triggered by validator or meta
            budget.replans_used += 1
            plan_dirty = False

            # Check open hypotheses for follow-up boundary tasks
            hypotheses = dict(state.get("hypotheses") or {})
            for hyp_id, hyp in hypotheses.items():
                if hyp.status == "open":
                    # Generate follow-up tasks if not already created
                    follow_up_ids = []
                    for val in [0, -1, 50001]:
                        f_id = f"followup_hyp_{hyp_id}_{val}"
                        follow_up_ids.append(f_id)
                        if f_id not in plan:
                            plan[f_id] = SubTask(
                                id=f_id,
                                endpoint="/v1/restaurants/nearby",
                                category="boundary",
                                objective=f"Follow-up for hypothesis {hyp_id}: radius={val}",
                                parent_id=hyp_id,
                                test_case=TestCase(
                                    method="GET",
                                    path="/v1/restaurants/nearby",
                                    query={"lat": 37.77, "lng": -122.41, "radius": val},
                                    expectation=Expectation(status_codes=[400], basis="documented"),
                                ),
                            )
                    hyp.follow_up_task_ids = follow_up_ids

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
            if current_task and current_task.test_case:
                base_url = state.get("base_url", "http://testserver").rstrip("/")
                path = current_task.test_case.path or current_task.test_case.endpoint or ""
                url = f"{base_url}{path}" if path.startswith("/") else f"{base_url}/{path}"
                tool_args = {
                    "method": current_task.test_case.method,
                    "url": url,
                    "query": current_task.test_case.query,
                    "headers": current_task.test_case.headers,
                    "body": current_task.test_case.body,
                }

        config = state.get("config") or {}
        is_interactive = config.get("interactive", False)
        status = state.get("status", "running")
        if pending_meta and pending_meta.name == "request_clarification" and is_interactive:
            status = "awaiting_input"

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
            import json, time
            from app import db
            try:
                db.save_run(
                    run_id=run_id,
                    status=status,
                    created_at=state.get("created_at") or time.time(),
                    config_json=json.dumps(config),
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
            "status": status,
            "decision_log": [entry],
        }

    return planner_node
