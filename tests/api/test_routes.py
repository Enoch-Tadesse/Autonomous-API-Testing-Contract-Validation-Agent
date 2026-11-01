from __future__ import annotations
import asyncio
import json
import uuid
import pytest
import httpx
from httpx import ASGITransport

from app.agent.nodes.synthesizer import ReportNarrative
from app.validation.semantic import SemanticVerdict
from app.tools.rag_search import execute_rag_search, RagSearchArgs
from tests.conftest import FakeChatModel


SAMPLE_OPENAPI_YAML = """
openapi: "3.0.0"
info:
  title: "Test Restaurant API"
  version: "1.0.0"
paths:
  /v1/restaurants/nearby:
    get:
      summary: "Nearby restaurants"
      parameters:
        - name: "lat"
          in: "query"
          required: true
          schema:
            type: "number"
        - name: "lng"
          in: "query"
          required: true
          schema:
            type: "number"
      responses:
        "200":
          description: "OK"
"""


@pytest.fixture
def api_model():
    return FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified"),
        ReportNarrative(summary="API routes validated successfully", recommendations=[]),
    ])


@pytest.mark.asyncio
async def test_health():
    from app.main import app
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_post_runs_valid_inline_spec(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {"interactive": False, "max_steps": 15},
                },
            )
            assert resp.status_code == 202
            data = resp.json()
            assert "run_id" in data
            assert data["status"] in ("running", "complete")


@pytest.mark.asyncio
async def test_post_runs_invalid_yaml_returns_422():
    from app.main import app
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/runs",
            json={
                "spec": "openapi: 3.0.0\npaths: [invalid: yaml: syntax: :",
                "base_url": "http://testserver",
            },
        )
        assert resp.status_code == 422


@pytest.mark.asyncio
async def test_post_runs_missing_base_url_returns_422():
    from app.main import app
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/runs",
            json={
                "spec": SAMPLE_OPENAPI_YAML,
            },
        )
        assert resp.status_code == 422


@pytest.mark.asyncio
async def test_get_run_progress_and_budget(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {"interactive": False, "max_steps": 10},
                },
            )
            run_id = create_resp.json()["run_id"]

            # Wait for background task to complete
            for _ in range(50):
                get_resp = await client.get(f"/runs/{run_id}")
                assert get_resp.status_code == 200
                data = get_resp.json()
                if data["status"] in ("complete", "partial", "failed"):
                    break
                await asyncio.sleep(0.05)

            assert data["status"] in ("complete", "partial")
            assert "budget_used" in data
            assert data["budget_used"]["steps_used"] > 0


@pytest.mark.asyncio
async def test_get_run_state_redacted(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    secret_token = "tok_super_secret_jwt_key_12345"

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {
                        "interactive": False,
                        "headers": {"Authorization": f"Bearer {secret_token}"},
                    },
                },
            )
            run_id = create_resp.json()["run_id"]

            for _ in range(50):
                r = await client.get(f"/runs/{run_id}")
                if r.json()["status"] in ("complete", "partial"):
                    break
                await asyncio.sleep(0.05)

            state_resp = await client.get(f"/runs/{run_id}/state")
            assert state_resp.status_code == 200
            content_str = state_resp.text
            assert secret_token not in content_str


@pytest.mark.asyncio
async def test_get_run_trace_ordered(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {"interactive": False},
                },
            )
            run_id = create_resp.json()["run_id"]

            for _ in range(50):
                r = await client.get(f"/runs/{run_id}")
                if r.json()["status"] in ("complete", "partial"):
                    break
                await asyncio.sleep(0.05)

            trace_resp = await client.get(f"/runs/{run_id}/trace")
            assert trace_resp.status_code == 200
            entries = trace_resp.json()
            assert isinstance(entries, list)
            assert len(entries) > 0
            steps = [e["step"] for e in entries]
            assert steps == sorted(steps)


@pytest.mark.asyncio
async def test_get_run_events_sse(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {"interactive": False},
                },
            )
            run_id = create_resp.json()["run_id"]

            for _ in range(50):
                r = await client.get(f"/runs/{run_id}")
                if r.json()["status"] in ("complete", "partial"):
                    break
                await asyncio.sleep(0.05)

            events_resp = await client.get(f"/runs/{run_id}/events")
            assert events_resp.status_code == 200
            assert "text/event-stream" in events_resp.headers.get("content-type", "")
            assert "data:" in events_resp.text


@pytest.mark.asyncio
async def test_post_run_documents_ingest_and_rag(tmp_path):
    from app.main import app
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    run_id = f"run_doc_{uuid.uuid4().hex[:6]}"

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Ingest Markdown document
        md_content = b"# API Contract Rules\n\nNegative radius must return HTTP 400 Bad Request.\n\nAll distances are returned in meters."
        files = {"file": ("contract.md", md_content, "text/markdown")}
        resp = await client.post(f"/runs/{run_id}/documents", files=files)
        assert resp.status_code in (200, 201)
        data = resp.json()
        assert data["chunks_ingested"] >= 1

        # Verify via execute_rag_search
        rag_res = execute_rag_search(RagSearchArgs(query="negative radius", run_id=run_id, persist_dir=str(tmp_path / "chroma")))
        assert rag_res.status == "ok"
        assert len(rag_res.chunks) > 0
        assert any("negative radius" in c["text"].lower() for c in rag_res.chunks)

        # Unsupported type returns 415
        bad_files = {"file": ("malicious.exe", b"MZ...", "application/octet-stream")}
        bad_resp = await client.post(f"/runs/{run_id}/documents", files=bad_files)
        assert bad_resp.status_code == 415


@pytest.mark.asyncio
async def test_post_run_resume_lifecycle(target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    # 1. 404 for unknown id
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r404 = await client.post("/runs/non_existent_run_id/resume", json={"answer": "400"})
        assert r404.status_code == 404

    # 2. Interactive run pauses on request_clarification
    model = FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified"),
        ReportNarrative(summary="Completed after resume", recommendations=[]),
    ])
    app.state.llm_factory = lambda: model

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {"interactive": True, "max_steps": 15},
                },
            )
            run_id = create_resp.json()["run_id"]

            # Wait for pause or completion
            for _ in range(50):
                r = await client.get(f"/runs/{run_id}")
                if r.json()["status"] in ("awaiting_input", "complete"):
                    break
                await asyncio.sleep(0.05)

            status = r.json()["status"]
            if status == "awaiting_input":
                # Resume paused run
                resume_resp = await client.post(f"/runs/{run_id}/resume", json={"answer": "treat negative radius as invalid"})
                assert resume_resp.status_code == 200

                # Check completion
                for _ in range(50):
                    r_done = await client.get(f"/runs/{run_id}")
                    if r_done.json()["status"] == "complete":
                        break
                    await asyncio.sleep(0.05)
                assert r_done.json()["status"] == "complete"

                # Resuming non-paused completed run returns 409
                r409 = await client.post(f"/runs/{run_id}/resume", json={"answer": "again"})
                assert r409.status_code == 409


@pytest.mark.asyncio
async def test_get_run_report_formats(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {"interactive": False, "max_steps": 5},
                },
            )
            run_id = create_resp.json()["run_id"]

            # Verify 409 if requested while running
            r_check = await client.get(f"/runs/{run_id}")
            if r_check.json()["status"] == "running":
                rep_running = await client.get(f"/runs/{run_id}/report")
                assert rep_running.status_code == 409

            for _ in range(100):
                r = await client.get(f"/runs/{run_id}")
                if r.json()["status"] in ("complete", "partial"):
                    break
                await asyncio.sleep(0.05)

            assert r.json()["status"] in ("complete", "partial")

            # Markdown report
            rep_md = await client.get(f"/runs/{run_id}/report?format=md")
            assert rep_md.status_code == 200
            assert "# " in rep_md.text

            # JSON report
            rep_json = await client.get(f"/runs/{run_id}/report?format=json")
            assert rep_json.status_code == 200
            assert isinstance(rep_json.json(), dict)

            # Unknown run report returns 404
            rep_404 = await client.get("/runs/unknown_run_report/report")
            assert rep_404.status_code == 404


@pytest.mark.asyncio
async def test_delete_run_cancel(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {"interactive": False, "max_steps": 50},
                },
            )
            run_id = create_resp.json()["run_id"]

            # Cancel immediately
            del_resp = await client.delete(f"/runs/{run_id}")
            assert del_resp.status_code in (200, 404)
            if del_resp.status_code == 200:
                assert del_resp.json()["stop_reason"] == "cancelled"

            get_resp = await client.get(f"/runs/{run_id}")
            assert get_resp.status_code == 200
            assert get_resp.json()["status"] in ("failed", "complete")


@pytest.mark.asyncio
async def test_concurrency_parallel_runs(target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: FakeChatModel(queue=[
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified 1"),
        ReportNarrative(summary="Report 1", recommendations=[]),
        SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="Verified 2"),
        ReportNarrative(summary="Report 2", recommendations=[]),
    ])
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Start run 1 and run 2 in parallel
            r1_fut = client.post("/runs", json={"spec": SAMPLE_OPENAPI_YAML, "base_url": "http://testserver"})
            r2_fut = client.post("/runs", json={"spec": SAMPLE_OPENAPI_YAML, "base_url": "http://testserver"})
            resp1, resp2 = await asyncio.gather(r1_fut, r2_fut)

            id1 = resp1.json()["run_id"]
            id2 = resp2.json()["run_id"]
            assert id1 != id2

            for _ in range(50):
                g1 = await client.get(f"/runs/{id1}")
                g2 = await client.get(f"/runs/{id2}")
                if g1.json()["status"] in ("complete", "partial") and g2.json()["status"] in ("complete", "partial"):
                    break
                await asyncio.sleep(0.05)

            s1 = await client.get(f"/runs/{id1}/state")
            s2 = await client.get(f"/runs/{id2}/state")
            assert s1.json().get("run_id") == id1
            assert s2.json().get("run_id") == id2


@pytest.mark.asyncio
async def test_secret_exposure_scan(api_model, target_api, monkeypatch, tmp_path):
    from app.main import app
    from app.tools import http_request
    app.state.llm_factory = lambda: api_model
    app.state.db_path = str(tmp_path / "app.sqlite")
    app.state.checkpoints_path = str(tmp_path / "checkpoints.sqlite")

    secret_string = "tok_seeded_secret_test_exposure_token_xyz987"

    async with target_api() as client_target:
        monkeypatch.setattr(http_request, "_test_client", client_target, raising=False)

        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "spec": SAMPLE_OPENAPI_YAML,
                    "base_url": "http://testserver",
                    "config": {
                        "interactive": False,
                        "auth_token": secret_string,
                        "headers": {"X-API-Key": secret_string},
                    },
                },
            )
            run_id = create_resp.json()["run_id"]

            for _ in range(50):
                r = await client.get(f"/runs/{run_id}")
                if r.json()["status"] in ("complete", "partial"):
                    break
                await asyncio.sleep(0.05)

            # Scan responses
            r_get = await client.get(f"/runs/{run_id}")
            r_state = await client.get(f"/runs/{run_id}/state")
            r_trace = await client.get(f"/runs/{run_id}/trace")
            r_events = await client.get(f"/runs/{run_id}/events")
            r_rep_md = await client.get(f"/runs/{run_id}/report?format=md")

            for text in (r_get.text, r_state.text, r_trace.text, r_events.text, r_rep_md.text):
                assert secret_string not in text
