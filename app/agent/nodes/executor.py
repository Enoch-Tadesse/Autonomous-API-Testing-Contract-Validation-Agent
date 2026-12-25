from __future__ import annotations
import asyncio
import inspect
import logging
import time
import uuid
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse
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
from app.agent.invocation import build_tool_args
from app.agent.decisions import log_decision
from app.agent.routers import decide_after_executor
from app.report.builder import ToolInvocation
from app.spec.parser import parse_openapi
from app.tools.generators import generate_endpoint_subtasks
from app.tools.registry import REGISTRY
from app.validation.redact import redact_data
from app.tools import (
    http_request,
    web_search,
    run_python,
    query_results_db,
    rag_search,
    sys_inspect,
    read_file,
    schema_validate,
)
from app.tools.http_request import HttpRequestArgs, HttpGateState
from app.tools.web_search import WebSearchArgs
from app.tools.run_python import RunPythonArgs
from app.tools.query_results_db import QueryResultsDbArgs
from app.tools.rag_search import RagSearchArgs
from app.tools.sys_inspect import SysInspectArgs
from app.tools.read_file import ReadFileArgs
from app.tools.schema_validate import SchemaValidateArgs


logger = logging.getLogger(__name__)


def _generated_cases(spec: Any, endpoint: str) -> List[Dict[str, Any]]:
    """Build the endpoint's test cases without running generated code."""
    if not spec:
        return []
    return [
        task.test_case.model_dump(include={"method", "path", "query", "mutated_field"})
        for ep in parse_openapi(spec)
        if endpoint.split()[-1:] == [ep.path]
        for task in generate_endpoint_subtasks(ep)
        if task.test_case
    ]


def make_executor(llm_factory: Callable[[], Any]):
    @budgeted(node_name="executor")
    async def executor_node(state: AgentState) -> Dict[str, Any]:
        plan: Dict[str, SubTask] = dict(state.get("plan") or {})
        current_task_id = state.get("current_task_id")
        current_task = plan.get(current_task_id) if current_task_id else None

        budget: Budget = state.get("budget")
        if not budget:
            budget = Budget(max_steps=50, max_tool_calls=50, max_replans=5, max_wall_clock_s=60)

        if not current_task:
            updated_state = {**state, "budget": budget}
            entry = log_decision(updated_state, "executor", decide_after_executor)
            return {"budget": budget, "decision_log": [entry]}

        current_task.status = "in_progress"
        current_task.attempts += 1
        tool_name = state.get("selected_tool") or current_task.primary_tool or "http_request"
        tool_args = dict(state.get("tool_args") or {})


        # API responses are untrusted, so a model that has read one must not be able to move a
        # task with a fixed test onto another tool (for example run_python).
        has_fixed_tool = bool(current_task.test_case or current_task.tool_args)

        # Argument repair on preflight failure or parameter adjustment from critique
        last_exec = state.get("last_exec")
        critiques = state.get("critique_feedback", [])
        task_critiques = [c for c in critiques if c.subtask_id == current_task.id]

        if last_exec and last_exec.status == "arg_error":
            try:
                llm = llm_factory()
                structured = llm.with_structured_output(ToolInvocation)
                from app.agent.prompts import ARG_REPAIR_PROMPT
                prompt = ARG_REPAIR_PROMPT.format(
                    tool_name=tool_name,
                    task_id=current_task.id,
                    objective=current_task.objective,
                    error=last_exec.error or "Unknown error",
                    feedback=critiques[-1].feedback if critiques else "Fix invalid arguments",
                    current_args=str(tool_args),
                )
                if inspect.iscoroutinefunction(getattr(structured, "ainvoke", None)):
                    inv: ToolInvocation = await structured.ainvoke(prompt)
                else:
                    inv: ToolInvocation = structured.invoke(prompt)
                if inv and (inv.tool == tool_name or not has_fixed_tool):
                    tool_name = inv.tool
                    tool_args = inv.args
            except Exception as exc:
                logger.warning("LLM argument repair failed for %s: %s", current_task.id, exc)
        elif task_critiques and task_critiques[-1].suggested_action == "adjust_args":
            try:
                llm = llm_factory()
                structured = llm.with_structured_output(ToolInvocation)
                from app.agent.prompts import RETRY_PROMPT
                prompt = RETRY_PROMPT.format(
                    task_id=current_task.id,
                    objective=current_task.objective,
                    tool_name=tool_name,
                    error_detail=last_exec.error if last_exec else "Validation failed",
                    critique_feedback=task_critiques[-1].feedback,
                )
                if inspect.iscoroutinefunction(getattr(structured, "ainvoke", None)):
                    inv: ToolInvocation = await structured.ainvoke(prompt)
                else:
                    inv: ToolInvocation = structured.invoke(prompt)
                if inv and (inv.tool == tool_name or not has_fixed_tool):
                    tool_name = inv.tool
                    tool_args = inv.args
            except Exception as exc:
                logger.warning("LLM argument repair failed for %s: %s", current_task.id, exc)
        elif not tool_args:
            tool_args = build_tool_args(current_task, state.get("base_url", "http://testserver"))
            if not tool_args and tool_name != "deterministic_generators":
                try:
                    llm = llm_factory()
                    structured = llm.with_structured_output(ToolInvocation)
                    prompt = f"Invoke tool for subtask {current_task.id}: {current_task.objective}"
                    if inspect.iscoroutinefunction(getattr(structured, "ainvoke", None)):
                        inv: ToolInvocation = await structured.ainvoke(prompt)
                    else:
                        inv: ToolInvocation = structured.invoke(prompt)
                    if inv:
                        tool_name = inv.tool
                        tool_args = inv.args
                except Exception as exc:
                    logger.warning("LLM tool selection failed for %s: %s", current_task.id, exc)

        # 1. Preflight argument validation against Registry
        reg_entry = REGISTRY.get(tool_name)
        call_id = f"c_{uuid.uuid4().hex[:12]}"
        ev_id = f"ev_{uuid.uuid4().hex[:12]}"
        retry_count = dict(state.get("retry_count") or {})
        tool_health = dict(state.get("tool_health") or {})
        retry_key = f"{current_task.id}:{tool_name}"

        # If this is an execution retry, track retry count
        if current_task.attempts > 1 and (not last_exec or last_exec.status != "arg_error"):
            retry_count[retry_key] = current_task.attempts - 1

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
                th = tool_health.get(tool_name, {"consecutive_failures": 0, "disabled": False})
                th["consecutive_failures"] = th.get("consecutive_failures", 0) + 1
                if th["consecutive_failures"] >= 5:
                    th["disabled"] = True
                tool_health[tool_name] = th

                updated_state = {
                    **state,
                    "plan": plan,
                    "last_exec": exec_res,
                    "retry_count": retry_count,
                    "tool_health": tool_health,
                    "budget": budget,
                }
                entry = log_decision(updated_state, "executor", decide_after_executor)
                return {
                    "plan": plan,
                    "last_exec": exec_res,
                    "retry_count": retry_count,
                    "tool_health": tool_health,
                    "budget": budget,
                    "decision_log": [entry],
                }
        else:
            validated_args = tool_args

        # Back off only after infrastructure failures; confirmation reruns need no delay
        backoff_base_s = state.get("config", {}).get("backoff_base_s", 0.0)
        after_infra_failure = bool(task_critiques) and task_critiques[-1].issue_type == "infra_failure"
        if backoff_base_s > 0 and current_task.attempts > 1 and after_infra_failure:
            delay = min(backoff_base_s * (2 ** (current_task.attempts - 1)), 4.0)
            await asyncio.sleep(delay)

        # 2. Tool Execution
        budget.tool_calls_used += 1
        start_time = time.time()
        tool_status = "ok"
        tool_error: Optional[str] = None
        tool_response: Dict[str, Any] = {}

        # Contracts and responses are untrusted, so a run can limit which tools they could lead the model to
        allowed_tools = (state.get("config") or {}).get("allowed_tools")

        try:
            if allowed_tools is not None and tool_name not in allowed_tools:
                tool_status = "blocked"
                tool_error = f"Tool {tool_name} is not allowed in this run"
            elif tool_name == "http_request":
                config = state.get("config", {})
                gate = HttpGateState(
                    base_url=state.get("base_url", "http://testserver"),
                    allow_mutating=config.get("allow_mutating", False),
                    max_calls_per_endpoint=config.get("max_calls_per_endpoint", 100),
                )
                for call in state.get("tool_calls") or []:
                    if call.tool == "http_request" and call.args.get("url"):
                        key = f"{str(call.args.get('method', '')).upper()} {urlparse(str(call.args['url'])).path}"
                        gate.call_counts[key] = gate.call_counts.get(key, 0) + 1
                res = await http_request.execute_http_request(
                    validated_args, gate=gate, timeout_s=config.get("request_timeout_s", 10.0)
                )
                tool_status = res.status
                tool_error = res.error
                tool_response = res.response
            elif tool_name == "web_search":
                res = await web_search.execute_web_search(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"results": res.results}
            elif tool_name == "run_python":
                res = run_python.execute_run_python(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"stdout": res.stdout, "stderr": res.stderr, "exit_code": res.exit_code}
            elif tool_name == "query_results_db":
                res = query_results_db.execute_query_results_db(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"rows": res.rows}
            elif tool_name == "rag_search":
                res = rag_search.execute_rag_search(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"chunks": res.chunks}
            elif tool_name == "sys_inspect":
                res = sys_inspect.execute_sys_inspect(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"stdout": res.stdout, "stderr": res.stderr, "exit_code": res.exit_code}
            elif tool_name == "read_file":
                res = read_file.execute_read_file(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"content": res.content}
            elif tool_name == "schema_validate":
                res = schema_validate.execute_schema_validate(validated_args)
                tool_status = res.status
                tool_error = res.error
                tool_response = {"valid": res.valid, "errors": res.errors}
            elif tool_name == "deterministic_generators":
                tool_status = "ok"
                tool_error = None
                tool_response = {"cases": _generated_cases(state.get("spec"), current_task.endpoint)}
            else:
                tool_status = "tool_error"
                tool_error = f"Unknown tool: {tool_name}"
        except Exception as ex:
            tool_status = "tool_error"
            tool_error = str(ex)

        duration_ms = max(1.0, (time.time() - start_time) * 1000.0)

        # A tool that rejects its arguments at run time uses up a retry, like a preflight failure
        if tool_status == "arg_error":
            retry_count[retry_key] = retry_count.get(retry_key, 0) + 1

        # 3. Tool Health Update. Retries of one task count once, so a single broken endpoint
        # cannot disable a tool that works everywhere else.
        th = dict(tool_health.get(tool_name, {"consecutive_failures": 0, "disabled": False}))
        if tool_status in ("ok", "empty"):
            th["consecutive_failures"] = 0
        elif th.get("last_failed_task") != current_task.id:
            th["last_failed_task"] = current_task.id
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

        run_id = state.get("run_id")
        if run_id:
            cfg = state.get("config") or {}
            db_path = cfg.get("db_path", "data/app.sqlite")
            import json
            from app import db
            try:
                db.save_evidence(
                    run_id=run_id,
                    evidence_id=ev_id,
                    call_id=call_id,
                    subtask_id=current_task.id,
                    request_json=json.dumps(evidence.request, default=str),
                    response_json=json.dumps(evidence.response, default=str),
                    db_path=db_path,
                )
            except Exception:
                pass

        updated_state = {
            **state,
            "plan": plan,
            "last_exec": exec_res,
            "tool_calls": [record],
            "tool_evidence": {ev_id: evidence},
            "tool_health": tool_health,
            "retry_count": retry_count,
            "budget": budget,
        }

        entry = log_decision(updated_state, "executor", decide_after_executor)

        return {
            "plan": plan,
            "last_exec": exec_res,
            "tool_calls": [record],
            "tool_evidence": {ev_id: evidence},
            "tool_health": tool_health,
            "retry_count": retry_count,
            "budget": budget,
            "decision_log": [entry],
        }

    return executor_node
