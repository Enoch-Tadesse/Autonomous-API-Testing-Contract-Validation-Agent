from __future__ import annotations
import functools
import inspect
import time
from typing import Any, Callable, Optional
from app.agent.state import AgentState, Budget


def budget_exhausted(state: AgentState | dict[str, Any]) -> Optional[str]:
    b: Budget = state.get("budget")  # type: ignore
    if not b:
        return None
    if b.steps_used >= b.max_steps:
        return "step_budget"
    if b.tool_calls_used >= b.max_tool_calls:
        return "tool_call_budget"
    if b.started_at > 0 and (time.time() - b.started_at) >= b.max_wall_clock_s:
        return "wall_clock"
    return None


def budgeted(node_fn: Callable) -> Callable:
    is_async = inspect.iscoroutinefunction(node_fn)

    if is_async:
        @functools.wraps(node_fn)
        async def async_wrapper(state: AgentState, *args: Any, **kwargs: Any) -> Any:
            b = state.get("budget")
            if b:
                b.steps_used += 1
            return await node_fn(state, *args, **kwargs)
        return async_wrapper
    else:
        @functools.wraps(node_fn)
        def sync_wrapper(state: AgentState, *args: Any, **kwargs: Any) -> Any:
            b = state.get("budget")
            if b:
                b.steps_used += 1
            return node_fn(state, *args, **kwargs)
        return sync_wrapper
