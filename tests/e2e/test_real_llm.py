from __future__ import annotations
import os
import yaml
import pytest
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_graph
from app.agent.llm import get_llm
from app.agent.state import AgentState, Budget
from app.tools import http_request
from app.validation.redact import redact_data


def load_target_spec() -> dict:
    spec_path = os.path.join(os.path.dirname(__file__), "../../target_api/openapi.yaml")
    with open(spec_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


async def execute_run(graph, spec: dict, base_url: str, max_steps: int = 40) -> tuple[dict, list[str]]:
    run_id = "test_real_llm_run"
    b = Budget(
        max_steps=max_steps,
        max_tool_calls=60,
        max_replans=3,
        max_wall_clock_s=300,
        max_retries_per_tool=2,
        max_attempts_per_task=4,
    )
    initial_state: AgentState = {
        "run_id": run_id,
        "base_url": base_url,
        "config": {"interactive": False, "max_steps": max_steps, "base_url": base_url},
        "spec": spec,
        "source_path": None,
        "plan": {},
        "plan_dirty": False,
        "current_task_id": None,
        "selected_tool": None,
        "tool_args": {},
        "last_exec": None,
        "tool_calls": [],
        "tool_evidence": {},
        "claims": [],
        "validation": None,
        "critique_feedback": [],
        "hypotheses": {},
        "findings": {},
        "retry_count": {},
        "tool_health": {},
        "budget": b,
        "pending_meta": None,
        "meta_result": None,
        "clarifications": [],
        "decision_log": [],
        "status": "running",
    }

    config = {"configurable": {"thread_id": run_id}, "recursion_limit": max_steps * 3 + 20}
    visited_nodes = []
    async for output in graph.astream(initial_state, config=config, stream_mode="updates"):
        for node_name in output.keys():
            visited_nodes.append(node_name)

    snapshot = await graph.aget_state(config)
    return snapshot.values, visited_nodes


@pytest.mark.llm
@pytest.mark.asyncio
async def test_h01_clean_target(target_api, monkeypatch):
    """H01: Clean target, no bugs. Complete status, 0 confirmed defects."""
    spec = load_target_spec()
    async with target_api(bugs=[], faults=[]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=25)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        assert len(confirmed) == 0, f"Expected 0 confirmed findings on clean target, got: {confirmed}"
        assert final_state.get("status") in ("complete", "partial")
        assert final_state["budget"].steps_used <= 40


@pytest.mark.llm
@pytest.mark.asyncio
async def test_b01_radius_min(target_api, monkeypatch):
    """B01: BUG_RADIUS_MIN. Confirmed contract violation on radius."""
    spec = load_target_spec()
    async with target_api(bugs=["BUG_RADIUS_MIN"], faults=[]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=35)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        assert len(confirmed) >= 1, "Expected at least 1 confirmed finding for BUG_RADIUS_MIN"
        target_f = next((f for f in confirmed if f.classification == "contract_violation" and "radius" in f.actual.lower() or "radius" in f.expected.lower() or "radius" in str(f.repro).lower()), None)
        assert target_f is not None or any(f.classification == "contract_violation" for f in confirmed)
        for f in confirmed:
            assert len(f.evidence_ids) >= 2
            assert len(f.repro) > 0


@pytest.mark.llm
@pytest.mark.asyncio
async def test_b02_distance_string(target_api, monkeypatch):
    """B02: BUG_DISTANCE_STRING. Confirmed schema mismatch on distance."""
    spec = load_target_spec()
    async with target_api(bugs=["BUG_DISTANCE_STRING"], faults=[]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=25)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        schema_findings = [f for f in confirmed if f.classification == "schema_mismatch"]
        assert len(schema_findings) >= 1, f"Expected confirmed schema_mismatch for BUG_DISTANCE_STRING, got {confirmed}"
        for f in schema_findings:
            assert len(f.evidence_ids) >= 2
            assert len(f.repro) > 0


@pytest.mark.llm
@pytest.mark.asyncio
async def test_b03_lat_range(target_api, monkeypatch):
    """B03: BUG_LAT_RANGE. Confirmed contract violation for lat=91."""
    spec = load_target_spec()
    async with target_api(bugs=["BUG_LAT_RANGE"], faults=[]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=30)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        lat_findings = [f for f in confirmed if f.classification == "contract_violation" and ("lat" in f.actual.lower() or "lat" in f.expected.lower() or "lat" in str(f.repro).lower())]
        assert len(lat_findings) >= 1 or any(f.classification == "contract_violation" for f in confirmed)
        for f in confirmed:
            assert len(f.evidence_ids) >= 2
            assert len(f.repro) > 0


@pytest.mark.llm
@pytest.mark.asyncio
async def test_b04_missing_lng_500(target_api, monkeypatch):
    """B04: BUG_MISSING_LNG_500. Confirmed server error when lng is omitted."""
    spec = load_target_spec()
    async with target_api(bugs=["BUG_MISSING_LNG_500"], faults=[]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=30)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        server_errs = [f for f in confirmed if f.classification == "server_error"]
        assert len(server_errs) >= 1, f"Expected confirmed server_error for BUG_MISSING_LNG_500, got: {confirmed}"
        for f in server_errs:
            assert len(f.evidence_ids) >= 2
            assert len(f.repro) > 0


@pytest.mark.llm
@pytest.mark.asyncio
async def test_b05_page_dup(target_api, monkeypatch):
    """B05: BUG_PAGE_DUP. Confirmed pagination defect across pages."""
    spec = load_target_spec()
    async with target_api(bugs=["BUG_PAGE_DUP"], faults=[]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=35)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        pag_findings = [f for f in confirmed if f.classification == "pagination_defect"]
        assert len(pag_findings) >= 1, f"Expected confirmed pagination_defect for BUG_PAGE_DUP, got: {confirmed}"
        for f in pag_findings:
            assert len(f.evidence_ids) >= 2
            assert len(f.repro) > 0


@pytest.mark.llm
@pytest.mark.asyncio
async def test_b06_auth_bypass(target_api, monkeypatch):
    """B06: BUG_AUTH_BYPASS. Confirmed auth defect on protected endpoint."""
    spec = load_target_spec()
    async with target_api(bugs=["BUG_AUTH_BYPASS"], faults=[]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=40)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        auth_findings = [f for f in confirmed if f.classification == "auth_defect"]
        assert len(auth_findings) >= 1, f"Expected confirmed auth_defect for BUG_AUTH_BYPASS, got: {confirmed}"
        for f in auth_findings:
            assert len(f.evidence_ids) >= 2
            assert len(f.repro) > 0


@pytest.mark.llm
@pytest.mark.asyncio
async def test_f01_timeout_once(target_api, monkeypatch):
    """F01: FAULT_TIMEOUT_ONCE. Retry succeeds, recovery counted, 0 false defects."""
    spec = load_target_spec()
    async with target_api(bugs=[], faults=["FAULT_TIMEOUT_ONCE"]) as client:
        monkeypatch.setattr(http_request, "_test_client", client, raising=False)
        checkpointer = MemorySaver()
        graph = build_graph(checkpointer=checkpointer, llm_factory=get_llm)
        final_state, visited = await execute_run(graph, spec, "http://testserver", max_steps=25)

        confirmed = [f for f in final_state.get("findings", {}).values() if f.status == "confirmed"]
        assert len(confirmed) == 0, f"Expected 0 confirmed findings on transient fault, got: {confirmed}"
        assert final_state["budget"].steps_used <= 40
