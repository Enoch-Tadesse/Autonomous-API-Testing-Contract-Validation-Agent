from __future__ import annotations
import inspect
import time
import uuid
from typing import Any, Callable, Dict, List, Optional
from pydantic import ValidationError

from app.agent.state import (
    AgentState,
    Budget,
    Evidence,
    ExecResult,
    SubTask,
    ToolCallRecord,
)
from app.agent.budget import budgeted
from app.agent.decisions import log_decision
from app.agent.routers import decide_after_executor
from app.report.builder import ToolInvocation
from app.tools.registry import REGISTRY
from app.validation.redact import redact_data
from app.tools.http_request import execute_http_request, HttpRequestArgs, HttpGateState
from app.tools.web_search import execute_web_search, WebSearchArgs
from app.tools.run_python import execute_run_python, RunPythonArgs
from app.tools.query_results_db import execute_query_results_db, QueryResultsDbArgs
from app.tools.rag_search import execute_rag_search, RagSearchArgs
from app.tools.sys_inspect import execute_sys_inspect, SysInspectArgs
from app.tools.read_file import execute_read_file, ReadFileArgs
from app.tools.schema_validate import execute_schema_validate, SchemaValidateArgs


def make_executor(llm_factory: Callable[[], Any]):
    @budgeted(node_name="executor")
    async def executor_node(state: AgentState) -> Dict[str, Any]:
        plan: Dict[str, SubTask] = dict(state.get("plan") or {})
        current_task_id = state.get("current_task_id")
        current_task = plan.get(current_task_id) if current_task_id else None

        budget: Budget = state.get("budget")
        if not budget:
            budget = Budget(max_steps=50, max_tool_calls=50, max_replans=5, max_wall_clock_s=60)
        budget.steps_used += 1

        if not current_task:
            updated_state = {**state, "budget": budget}
            entry = log_decision(updated_state, "executor", decide_after_executor)
            return {"budget": budget, "decision_log": [entry]}

        current_task.status = "in_progress"
        current_task.attempts += 1
        tool_name = state.get("selected_tool") or current_task.primary_tool or "http_request"
        tool_args = dict(state.get("tool_args") or {})


        # If tool_args is empty, build from test_case or ask LLM
        if not tool_args:
            if current_task.test_case:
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
            else:
                try:
                    llm = llm_factory()
                    structured = llm.with_structured_output(ToolInvocation)
                    prompt = f"Invoke tool for subtask {current_task.id}: {current_task.objective}"
                    critiques = state.get("critique_feedback", [])
                    task_critiques = [c for c in critiques if c.subtask_id == current_task.id]
                    if task_critiques:
                        prompt += f"\nPrevious critique feedback: {task_critiques[-1].feedback}"
                    
                    if inspect.iscoroutinefunction(getattr(structured, "ainvoke", None)):
                        inv: ToolInvocation = await structured.ainvoke(prompt)
                    else:
                        inv: ToolInvocation = structured.invoke(prompt)
                    
                    if inv:
                        tool_name = inv.tool
                        tool_args = inv.args
                except Exception:
                    pass

        # 1. Preflight argument validation against Registry
        reg_entry = REGISTRY.get(tool_name)
        call_id = f"c_{uuid.uuid4().hex[:6]}"
        ev_id = f"ev_{uuid.uuid4().hex[:6]}"
        retry_count = dict(state.get("retry_count") or {})
        tool_health = dict(state.get("tool_health") or {})
        retry_key = f"{current_task.id}:{tool_name}"

        if reg_entry:
            try:
                validated_args = reg_entry.args_model(**tool_args)
            except ValidationError as ve:
                retry_count[retry_key] = retry_count.get(retry_key, 0) + 1
                exec_res = ExecResult(
                    call_id=call_id,
                    tool=tool_name,
                    status="arg_error",
                    error=f"Argument validation failed: {str(ve)}",
                )
                updated_state = {
                    **state,
                    "plan": plan,
                    "last_exec": exec_res,
                    "retry_count": retry_count,
                    "budget": budget,
                }
                entry = log_decision(updated_state, "executor", decide_after_executor)
                return {
                    "plan": plan,
                    "last_exec": exec_res,
                    "retry_count": retry_count,
                    "budget": budget,
                    "decision_log": [entry],
                }
        else:
            validated_args = tool_args

        # 2. Tool Execution
        budget.tool_calls_used += 1
        start_time = time.time()
        tool_status = "ok"
        tool_error: Optional[str] = None
        tool_response: Dict[str, Any] = {}

        try:
            if tool_name == "http_request":
                config = state.get("config", {})
                gate = HttpGateState(
                    base_url=state.get("base_url", "http://testserver"),
                    allow_mutating=config.get("allow_mutating", False),
                )
                res = await execute_http_request(validated_args, gate=gate)
                tool_status = res.status
                tool_error = res.error
                tool_response = res.response
            elif tool_name == "web_search":
                res = await execute_web_search(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"results": res.results}
            elif tool_name == "run_python":
                res = execute_run_python(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"stdout": res.stdout, "stderr": res.stderr, "exit_code": res.exit_code}
            elif tool_name == "query_results_db":
                res = execute_query_results_db(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"rows": res.rows}
            elif tool_name == "rag_search":
                res = execute_rag_search(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"chunks": res.chunks}
            elif tool_name == "sys_inspect":
                res = execute_sys_inspect(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"stdout": res.stdout, "stderr": res.stderr, "exit_code": res.exit_code}
            elif tool_name == "read_file":
                res = execute_read_file(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"content": res.content}
            elif tool_name == "schema_validate":
                res = execute_schema_validate(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"valid": res.valid, "errors": res.errors}
            else:
                tool_status = "tool_error"
                tool_error = f"Unknown tool: {tool_name}"
        except Exception as ex:
            tool_status = "tool_error"
            tool_error = str(ex)

        duration_ms = max(1.0, (time.time() - start_time) * 1000.0)

        # 3. Tool Health Update
        th = tool_health.get(tool_name, {"consecutive_failures": 0, "disabled": False})
        if tool_status in ("ok", "empty"):
            th["consecutive_failures"] = 0
        else:
            th["consecutive_failures"] = th.get("consecutive_failures", 0) + 1
            if th["consecutive_failures"] >= 5:
                th["disabled"] = True
        tool_health[tool_name] = th

        # 4. Record ToolCallRecord & Evidence
        record_status = tool_status if tool_status in ("ok", "arg_error", "timeout", "tool_error", "empty", "nonzero_exit") else "tool_error"
        record = ToolCallRecord(
            call_id=call_id,
            subtask_id=current_task.id,
            tool=tool_name,
            args=redact_data(tool_args),
            started_at=start_time,
            duration_ms=duration_ms,
            status=record_status,
            error=tool_error,
            output_ref=ev_id,
        )

        evidence = Evidence(
            evidence_id=ev_id,
            id=ev_id,
            call_id=call_id,
            subtask_id=current_task.id,
            tool=tool_name,
            status=tool_status,
            request=redact_data(tool_args),
            response=tool_response,
            checks=[],
        )

        exec_res = ExecResult(
            call_id=call_id,
            tool=tool_name,
            status=tool_status,
            evidence_id=ev_id,
            error=tool_error,
        )

        updated_state = {
            **state,
            "plan": plan,
            "last_exec": exec_res,
            "tool_calls": [record],
            "tool_evidence": {ev_id: evidence},
            "tool_health": tool_health,
            "budget": budget,
        }

        entry = log_decision(updated_state, "executor", decide_after_executor)

        return {
            "plan": plan,
            "last_exec": exec_res,
            "tool_calls": [record],
            "tool_evidence": {ev_id: evidence},
            "tool_health": tool_health,
            "budget": budget,
            "decision_log": [entry],
        }

    return executor_node
