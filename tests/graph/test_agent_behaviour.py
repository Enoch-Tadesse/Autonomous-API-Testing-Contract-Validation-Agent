"""End-to-end agent runs against small APIs that have nothing in common with the bundled target."""
from __future__ import annotations
import time
from typing import Optional

import httpx
import pytest
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_graph
from app.agent.state import Budget
from app.tools import http_request

SPEC = {
    "openapi": "3.0.3",
    "paths": {
        "/books": {
            "get": {
                "parameters": [{"name": "max_price", "in": "query",
                                "schema": {"type": "integer", "minimum": 10, "maximum": 20, "default": 15}}],
                "responses": {
                    "200": {"description": "ok", "content": {"application/json": {"schema": {
                        "type": "object", "required": ["books"], "properties": {"books": {"type": "array"}}}}}},
                    "400": {"description": "bad"},
                },
            }
        }
    },
}


class NoLLM:
    def __call__(self):
        raise RuntimeError("no LLM configured")


def bookstore(enforce_minimum: bool = True, failures: int = 0, status_when_failing: int = 503) -> FastAPI:
    app = FastAPI()
    remaining = {"failures": failures}

    @app.get("/books")
    async def books(max_price: Optional[str] = None, authorization: Optional[str] = Header(None)):
        if remaining["failures"]:
            remaining["failures"] -= 1
            return JSONResponse({"error": "unavailable"}, status_code=status_when_failing)
        try:
            price = int(max_price) if max_price is not None else 15
        except ValueError:
            return JSONResponse({"error": "bad"}, status_code=400)
        if price > 20 or (price < 10 and enforce_minimum):
            return JSONResponse({"error": "bad"}, status_code=400)
        return {"books": []}

    return app


async def run_agent(app, monkeypatch, tmp_path, spec=SPEC, **config):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://books.test") as client:
        monkeypatch.setattr(http_request, "_test_client", client)
        state = {
            "run_id": "run_books",
            "base_url": "http://books.test",
            "config": {"interactive": False, "db_path": str(tmp_path / "app.sqlite"), **config},
            "spec": spec,
            "plan": {},
            "budget": Budget(max_steps=200, max_tool_calls=100, max_wall_clock_s=60, started_at=time.time()),
            "status": "running",
        }
        graph = build_graph(checkpointer=MemorySaver(), llm_factory=NoLLM())
        return await graph.ainvoke(state, {"configurable": {"thread_id": "t"}, "recursion_limit": 700})


async def test_finds_a_bug_in_an_unfamiliar_api(monkeypatch, tmp_path):
    state = await run_agent(bookstore(enforce_minimum=False), monkeypatch, tmp_path)
    assert state["status"] == "complete"
    (finding,) = [f for f in state["findings"].values() if f.status == "confirmed"]
    assert (finding.classification, finding.endpoint, finding.parameter) == ("contract_violation", "/books", "max_price")
    assert "max_price=" in finding.repro[0]
    follow_ups = {t.test_case.query["max_price"] for t in state["plan"].values() if t.parent_id}
    assert follow_ups == {9, 8, 21}


async def test_correct_api_has_no_findings(monkeypatch, tmp_path):
    state = await run_agent(bookstore(), monkeypatch, tmp_path)
    assert state["status"] == "complete"
    assert state["findings"] == {}
    assert {t.outcome for t in state["plan"].values()} == {"pass"}


async def test_undocumented_rejection_is_only_suspected(monkeypatch, tmp_path):
    operation = {**SPEC["paths"]["/books"]["get"]}
    operation["responses"] = {"200": operation["responses"]["200"]}
    spec = {**SPEC, "paths": {"/books": {"get": operation}}}
    state = await run_agent(bookstore(enforce_minimum=False), monkeypatch, tmp_path, spec=spec)
    (finding,) = state["findings"].values()
    assert (finding.status, finding.expectation_basis) == ("suspected", "inferred_prose")


async def test_recovers_from_a_short_outage_with_backoff(monkeypatch, tmp_path):
    state = await run_agent(bookstore(failures=2), monkeypatch, tmp_path, backoff_base_s=0.01)
    assert state["findings"] == {}
    assert {t.outcome for t in state["plan"].values()} == {"pass"}


async def test_stops_retrying_when_everything_is_down(monkeypatch, tmp_path):
    state = await run_agent(bookstore(failures=10_000), monkeypatch, tmp_path)
    tests = len(state["plan"])
    assert state["findings"] == {}
    assert {t.outcome for t in state["plan"].values()} == {"inconclusive"}
    # Three tests get their two retries; the rest are tried once
    assert len(state["tool_calls"]) == tests + 3 * 2
