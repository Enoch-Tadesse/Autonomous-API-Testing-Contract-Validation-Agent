import pytest
from pydantic import BaseModel
from typing import Literal


class SimpleOutput(BaseModel):
    value: str


class AnotherOutput(BaseModel):
    number: int


def test_fake_chat_model_returns_queued_outputs():
    from tests.conftest import FakeChatModel

    o1 = SimpleOutput(value="first")
    o2 = SimpleOutput(value="second")
    model = FakeChatModel(queue=[o1, o2])

    structured_model = model.with_structured_output(SimpleOutput)
    r1 = structured_model.invoke("test prompt")
    assert r1 == o1

    r2 = structured_model.invoke("another prompt")
    assert r2 == o2


@pytest.mark.asyncio
async def test_fake_chat_model_async_invoke():
    from tests.conftest import FakeChatModel

    o1 = SimpleOutput(value="async_val")
    model = FakeChatModel(queue=[o1])
    structured_model = model.with_structured_output(SimpleOutput)

    r = await structured_model.ainvoke("test")
    assert r == o1


def test_fake_chat_model_raises_on_empty_queue():
    from tests.conftest import FakeChatModel

    model = FakeChatModel(queue=[])
    structured = model.with_structured_output(SimpleOutput)

    with pytest.raises(RuntimeError, match="empty"):
        structured.invoke("test")


def test_fake_chat_model_raises_on_schema_mismatch():
    from tests.conftest import FakeChatModel

    o1 = AnotherOutput(number=42)
    model = FakeChatModel(queue=[o1])
    structured = model.with_structured_output(SimpleOutput)

    with pytest.raises(TypeError, match="schema"):
        structured.invoke("test")


def test_fault_injector_fires_and_records():
    from tests.conftest import FaultInjector, FaultRule, FaultEvent

    injector = FaultInjector([
        FaultRule(tool="http_request", when_call=2, fault="timeout"),
        FaultRule(tool="web_search", when_call="always", fault="empty"),
    ])

    def sample_tool(arg: str):
        return f"result: {arg}"

    wrapped_http = injector.wrap("http_request", sample_tool)
    wrapped_search = injector.wrap("web_search", sample_tool)

    # Call 1 on http_request: normal
    assert wrapped_http("call 1") == "result: call 1"
    assert len(injector.fired()) == 0

    # Call 2 on http_request: fault timeout
    with pytest.raises(TimeoutError):
        wrapped_http("call 2")
    assert len(injector.fired()) == 1
    event = injector.fired()[0]
    assert event.tool == "http_request"
    assert event.call_index == 2
    assert event.fault == "timeout"

    # web_search always empty
    res = wrapped_search("query")
    assert res == [] or res == "" or res is None or res == {"status": "empty"}
    assert len(injector.fired()) == 2
