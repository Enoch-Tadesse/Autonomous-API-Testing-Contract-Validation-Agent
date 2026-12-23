"""The API must use every input it accepts and must not leak or misuse them."""
from __future__ import annotations
import asyncio
import io
import json

import docx
import httpx
import pytest
import yaml
from httpx import ASGITransport

from app.main import app
from app.tools import http_request

TOKEN = "private-value-8842"
SPEC = yaml.safe_load(open("target_api/openapi.yaml", encoding="utf-8"))


def no_llm():
    raise RuntimeError("no LLM configured")


@pytest.fixture
async def api(target_api, monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("WORKSPACE_DIR", str(workspace))
    for name in ("MAX_STEPS", "MAX_TOOL_CALLS", "MAX_WALL_CLOCK_S", "MAX_RETRIES_PER_TOOL"):
        monkeypatch.delenv(f"DEFAULT_{name}", raising=False)
    monkeypatch.setattr(app.state, "llm_factory", no_llm, raising=False)
    monkeypatch.setattr(app.state, "db_path", str(tmp_path / "app.sqlite"), raising=False)
    monkeypatch.setattr(app.state, "checkpoints_path", str(tmp_path / "checkpoints.sqlite"), raising=False)
    async with target_api() as target:
        monkeypatch.setattr(http_request, "_test_client", target)
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client


async def start(api, **body) -> str:
    response = await api.post("/runs", json={"spec": SPEC, "base_url": "http://testserver", **body})
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


async def wait_for(api, run_id, *statuses):
    for _ in range(400):
        status = (await api.get(f"/runs/{run_id}")).json()["status"]
        if status in statuses:
            return status
        await asyncio.sleep(0.05)
    pytest.fail(f"run stayed {status}")


async def test_default_limits_let_a_whole_run_finish(api):
    run_id = await start(api)
    assert await wait_for(api, run_id, "complete", "partial", "failed") == "complete"


async def test_document_conflict_pauses_and_resumes(api):
    run_id = await start(api, docs="Radius maximum is 100,000 meters.", config={"interactive": True})
    await wait_for(api, run_id, "awaiting_input")
    assert (await api.get(f"/runs/{run_id}/report")).status_code == 409

    assert (await api.post(f"/runs/{run_id}/resume", json={"answer": "Follow the spec: 50000"})).status_code == 200
    assert await wait_for(api, run_id, "complete", "partial", "failed") == "complete"
    state = (await api.get(f"/runs/{run_id}/state")).json()
    assert [c["answer"] for c in state["clarifications"]] == ["Follow the spec: 50000"]
    assert (await api.post(f"/runs/{run_id}/resume", json={"answer": "again"})).status_code == 409


async def test_postman_requests_are_run(api):
    collection = json.load(open("tests/fixtures/postman_sample.json", encoding="utf-8"))
    run_id = await start(api, postman=json.dumps(collection))
    await wait_for(api, run_id, "complete")
    plan = (await api.get(f"/runs/{run_id}/state")).json()["plan"]
    assert plan["pm_001"]["outcome"] == "pass"
    assert (await api.post("/runs", json={
        "spec": SPEC, "base_url": "http://testserver", "postman": "{not json"})).status_code == 422


async def test_token_is_used_but_never_shown(api):
    run_id = await start(api, config={"auth_token": TOKEN})
    await wait_for(api, run_id, "complete", "partial")
    for path in ("", "/state", "/trace", "/events", "/report", "/report?format=json"):
        response = await api.get(f"/runs/{run_id}{path}")
        assert response.status_code == 200, path
        assert TOKEN not in response.text, path


@pytest.mark.parametrize("path", ["../secret.py", "/etc/passwd", "missing.py"])
async def test_source_path_cannot_leave_the_workspace(api, tmp_path, path):
    (tmp_path / "secret.py").write_text("x = 1")
    response = await api.post("/runs", json={"spec": SPEC, "base_url": "http://testserver", "source_path": path})
    assert response.status_code == 422


async def test_client_cannot_choose_the_report_folder(api, tmp_path):
    run_id = await start(api, config={"reports_dir": str(tmp_path / "elsewhere"), "max_steps": 5})
    await wait_for(api, run_id, "partial")
    assert not (tmp_path / "elsewhere").exists()


async def test_events_follow_the_run_to_its_end(api):
    run_id = await start(api, config={"backoff_base_s": 0})
    response = await api.get(f"/runs/{run_id}/events")  # opened while the run is still going
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["node"] == "synthesizer"
    # The report must be ready as soon as the stream ends, even if the last checkpoint is not written yet
    assert (await api.get(f"/runs/{run_id}/report")).status_code == 200


async def test_report_does_not_wait_for_the_last_checkpoint(api, monkeypatch):
    run_id = await start(api, config={"max_steps": 5})
    await wait_for(api, run_id, "partial")
    snapshot = await app.state.graph.aget_state({"configurable": {"thread_id": run_id}})
    stale = snapshot._replace(values={**snapshot.values, "status": "running"})

    async def lagging_state(config):
        return stale

    monkeypatch.setattr(app.state.graph, "aget_state", lagging_state)
    assert (await api.get(f"/runs/{run_id}")).json()["status"] == "partial"
    assert (await api.get(f"/runs/{run_id}/report")).status_code == 200


async def test_finished_run_cannot_be_cancelled(api):
    run_id = await start(api, config={"max_steps": 5})
    await wait_for(api, run_id, "partial")
    assert (await api.delete(f"/runs/{run_id}")).status_code == 409
    assert (await api.get(f"/runs/{run_id}")).json()["status"] == "partial"


async def test_docx_upload_is_read_and_damaged_files_are_rejected(api):
    document = docx.Document()
    document.add_paragraph("Radius must be positive.")
    document.add_paragraph("Distances are in meters.")
    buffer = io.BytesIO()
    document.save(buffer)
    response = await api.post("/runs/run_docs/documents", files={"file": ("rules.docx", buffer.getvalue())})
    assert response.json()["chunks_ingested"] == 2
    for name in ("broken.docx", "broken.pdf"):
        response = await api.post("/runs/run_docs/documents", files={"file": (name, b"not a document")})
        assert response.status_code == 422, name
