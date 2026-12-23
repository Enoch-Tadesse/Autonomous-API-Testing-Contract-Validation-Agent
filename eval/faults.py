from __future__ import annotations
import inspect
from typing import Any, Callable, List, Optional, Union, Literal
from pydantic import BaseModel


class FaultRule(BaseModel):
    tool: str
    when_call: Union[int, List[int], Literal["always"]]
    fault: Literal["timeout", "empty", "malformed_json", "raise", "nonzero_exit", "bad_args"]


class FaultEvent(BaseModel):
    tool: str
    call_index: int
    fault: str
    subtask_id: Optional[str] = None


class FaultedResult(BaseModel):
    """Has the fields of every tool result, so an injected fault takes the same path as a real one."""
    status: str
    error: Optional[str] = None
    response: dict[str, Any] = {}
    chunks: list[Any] = []
    results: list[Any] = []
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0


class FaultInjector:
    def __init__(self, rules: Optional[List[FaultRule]] = None):
        self.rules = rules or []
        self._counts: dict[str, int] = {}
        self._fired_events: list[FaultEvent] = []

    def wrap(self, tool_name: str, fn: Callable):
        is_async = inspect.iscoroutinefunction(fn)

        def _check_fault(call_idx: int) -> Optional[FaultRule]:
            for rule in self.rules:
                if rule.tool == tool_name:
                    if rule.when_call == "always":
                        return rule
                    elif isinstance(rule.when_call, int) and rule.when_call == call_idx:
                        return rule
                    elif isinstance(rule.when_call, list) and call_idx in rule.when_call:
                        return rule
            return None

        def _execute_fault(rule: FaultRule, call_idx: int):
            self._fired_events.append(FaultEvent(tool=tool_name, call_index=call_idx, fault=rule.fault))
            if rule.fault == "timeout":
                raise TimeoutError(f"Injected timeout for {tool_name}")
            elif rule.fault == "empty":
                return FaultedResult(status="empty")
            elif rule.fault == "malformed_json":
                return FaultedResult(status="ok", response={"status": 200, "headers": {}, "body": "{malformed:json"})
            elif rule.fault == "raise":
                raise RuntimeError(f"Injected exception for {tool_name}")
            elif rule.fault == "nonzero_exit":
                return FaultedResult(status="nonzero_exit", exit_code=1, error="Injected nonzero exit")
            elif rule.fault == "bad_args":
                return FaultedResult(status="arg_error", error="Injected bad args")
            return None

        if is_async:
            async def async_wrapped(*args, **kwargs):
                self._counts[tool_name] = self._counts.get(tool_name, 0) + 1
                call_idx = self._counts[tool_name]
                rule = _check_fault(call_idx)
                if rule:
                    return _execute_fault(rule, call_idx)
                return await fn(*args, **kwargs)
            return async_wrapped
        else:
            def sync_wrapped(*args, **kwargs):
                self._counts[tool_name] = self._counts.get(tool_name, 0) + 1
                call_idx = self._counts[tool_name]
                rule = _check_fault(call_idx)
                if rule:
                    return _execute_fault(rule, call_idx)
                return fn(*args, **kwargs)
            return sync_wrapped

    def fired(self) -> list[FaultEvent]:
        return list(self._fired_events)
