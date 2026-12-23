from __future__ import annotations
import asyncio
import inspect
from contextlib import asynccontextmanager
from typing import Any, Callable, List, Literal, Optional, Type, Union
import httpx
from httpx import ASGITransport
import pytest
from pydantic import BaseModel


@pytest.fixture(autouse=True)
def reports_dir(tmp_path, monkeypatch):
    """Keep reports written by tests out of the project."""
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))


class FaultRule(BaseModel):
    tool: str
    when_call: Union[int, List[int], Literal["always"]]
    fault: Literal["timeout", "empty", "malformed_json", "raise", "nonzero_exit", "bad_args"]


class FaultEvent(BaseModel):
    tool: str
    call_index: int
    fault: str
    subtask_id: Optional[str] = None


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
                return ""
            elif rule.fault == "malformed_json":
                return "{malformed:json"
            elif rule.fault == "raise":
                raise RuntimeError(f"Injected exception for {tool_name}")
            elif rule.fault == "nonzero_exit":
                return {"status": "nonzero_exit", "exit_code": 1, "error": "Injected nonzero exit"}
            elif rule.fault == "bad_args":
                return {"status": "arg_error", "error": "Injected bad args"}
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


class FakeStructuredRunnable:
    def __init__(self, parent_model: "FakeChatModel", schema: Type[BaseModel]):
        self.parent_model = parent_model
        self.schema = schema

    def invoke(self, *args, **kwargs) -> Any:
        return self._get_next()

    async def ainvoke(self, *args, **kwargs) -> Any:
        return self._get_next()

    def _get_next(self) -> Any:
        if not self.parent_model.queue:
            raise RuntimeError("FakeChatModel queue is empty")
        item = self.parent_model.queue.pop(0)
        if not isinstance(item, self.schema):
            raise TypeError(f"Expected schema {self.schema}, got {type(item)}")
        return item


class FakeChatModel:
    def __init__(self, queue: Optional[List[Any]] = None):
        self.queue = list(queue or [])

    def with_structured_output(self, schema: Type[BaseModel]) -> FakeStructuredRunnable:
        return FakeStructuredRunnable(self, schema)


def script(*outputs):
    return lambda: FakeChatModel(queue=list(outputs))


class TimeoutASGITransport(ASGITransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        timeout_dict = request.extensions.get("timeout", {})
        timeout_val = timeout_dict.get("read") if "read" in timeout_dict else timeout_dict.get("all")
        if timeout_val is not None:
            try:
                return await asyncio.wait_for(super().handle_async_request(request), timeout=timeout_val)
            except asyncio.TimeoutError:
                raise httpx.ReadTimeout(f"Request timed out after {timeout_val}s", request=request)
        return await super().handle_async_request(request)


@pytest.fixture
def target_api():
    from target_api.main import app, state

    @asynccontextmanager
    async def _make_client(bugs: Optional[List[str]] = None, faults: Optional[List[str]] = None):
        # Reset state
        state["bugs"] = set(bugs or [])
        state["faults"] = set(faults or [])
        state["fault_503_count"] = 0
        state["timeout_once_fired"] = False
        app.state.bugs = set(bugs or [])
        app.state.faults = set(faults or [])

        transport = TimeoutASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client

    return _make_client


@pytest.fixture
def fast_config():
    return {
        "base_url": "http://testserver",
        "interactive": False,
        "allow_mutating": False,
        "max_steps": 60,
        "max_tool_calls": 80,
        "max_retries_per_tool": 2,
        "max_attempts_per_task": 4,
        "max_replans": 5,
        "max_wall_clock_s": 60,
        "request_timeout_s": 10.0,
        "backoff_base_s": 0.0,
    }


@pytest.fixture
def fake_llm():
    return FakeChatModel


@pytest.fixture
def fault_injector():
    return FaultInjector


@pytest.fixture
def no_sleep(monkeypatch):
    async def immediate_sleep(*args, **kwargs):
        return None
    monkeypatch.setattr(asyncio, "sleep", immediate_sleep)
