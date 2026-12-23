from __future__ import annotations
import asyncio
import json
import os
import tempfile
import time
import uuid
import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from langgraph.types import Command

from app.agent.state import AgentState, Budget
from app.api.schemas import (
    CancelRunResponse,
    CreateRunRequest,
    CreateRunResponse,
    DocumentUploadResponse,
    ResumeRequest,
    ResumeResponse,
    RunStatusResponse,
)
from app.spec.docs_ingest import ingest_document_chunks
from app.spec.parser import parse_openapi
from app.tools.rag_search import index_spec_chunks
from app.validation.redact import redact_data
from app import db


router = APIRouter()

FINISHED = ("complete", "partial", "failed")


async def _load_run(request: Request, run_id: str) -> Optional[Dict[str, Any]]:
    """Read a run. The database marks it as finished just before its last checkpoint is written, so wait for that."""
    run_row = db.get_run(run_id, db_path=_get_db_path(request))
    task = getattr(request.app.state, "tasks", {}).get(run_id)
    if run_row and run_row["status"] in FINISHED and task and not task.done():
        await asyncio.wait({task}, timeout=5)
    return run_row


def _get_db_path(request: Request) -> str:
    return getattr(request.app.state, "db_path", "data/app.sqlite")


def _get_chroma_path(request: Request) -> str:
    # Allow test overrides if specified on app.state
    if hasattr(request.app.state, "chroma_path"):
        return request.app.state.chroma_path
    db_p = _get_db_path(request)
    if db_p != ":memory:" and not db_p.startswith("file:"):
        return str(Path(db_p).parent / "chroma")
    return "data/chroma"


@router.get("/health")
async def health_check():
    return {"status": "ok"}


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED, response_model=CreateRunResponse)
async def create_run(req: CreateRunRequest, request: Request):
    if not req.base_url:
        raise HTTPException(status_code=422, detail="base_url is required")

    # Parse spec
    spec_data: Dict[str, Any]
    if isinstance(req.spec, dict):
        spec_data = req.spec
    elif isinstance(req.spec, str):
        try:
            # Try JSON first then YAML
            if req.spec.strip().startswith("{"):
                spec_data = json.loads(req.spec)
            else:
                spec_data = yaml.safe_load(req.spec)
            if not isinstance(spec_data, dict):
                raise ValueError("Spec must be a mapping/dict")
        except Exception as ex:
            raise HTTPException(status_code=422, detail=f"Invalid OpenAPI YAML or JSON specification: {ex}")
    else:
        raise HTTPException(status_code=422, detail="Spec must be an inline string or dict")

    # Parse optional postman
    postman_data = None
    if req.postman:
        if isinstance(req.postman, dict):
            postman_data = req.postman
        elif isinstance(req.postman, str):
            try:
                postman_data = json.loads(req.postman)
            except json.JSONDecodeError as ex:
                raise HTTPException(status_code=422, detail=f"Invalid Postman collection: {ex}")

    # Only files inside the workspace may be read from the server
    source_path: Optional[str] = None
    if req.source_path:
        workspace = Path(os.environ.get("WORKSPACE_DIR", "workspace")).resolve()
        resolved = (workspace / req.source_path).resolve()
        if not resolved.is_relative_to(workspace) or not resolved.exists():
            raise HTTPException(status_code=422, detail="source_path must exist inside the workspace directory")
        source_path = str(resolved)

    run_id = f"run_{uuid.uuid4().hex[:8]}"
    db_path = _get_db_path(request)
    config = dict(req.config or {})
    config.pop("reports_dir", None)  # clients must not choose where the server writes
    config["base_url"] = req.base_url
    config["db_path"] = db_path
    config.setdefault("backoff_base_s", 0.5)

    b = Budget(
        max_steps=config.get("max_steps", int(os.environ.get("DEFAULT_MAX_STEPS", 200))),
        max_tool_calls=config.get("max_tool_calls", int(os.environ.get("DEFAULT_MAX_TOOL_CALLS", 100))),
        max_replans=config.get("max_replans", 5),
        max_wall_clock_s=config.get("max_wall_clock_s", int(os.environ.get("DEFAULT_MAX_WALL_CLOCK_S", 600))),
        max_retries_per_tool=config.get("max_retries_per_tool", int(os.environ.get("DEFAULT_MAX_RETRIES_PER_TOOL", 2))),
        max_attempts_per_task=config.get("max_attempts_per_task", 4),
        started_at=time.time(),
    )

    initial_state: AgentState = {
        "run_id": run_id,
        "base_url": req.base_url,
        "config": config,
        "spec": spec_data,
        "source_path": source_path,
        "doc_text": req.docs,
        "postman": postman_data,
        "conflicts": {},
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

    # Record run in DB
    db.save_run(
        run_id=run_id,
        status="running",
        created_at=time.time(),
        config_json=json.dumps(redact_data(config)),
        stop_reason=None,
        db_path=db_path,
    )

    # Launch background graph task
    graph = request.app.state.graph
    cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": b.max_steps * 3 + 20}

    async def _run_task():
        try:
            async for _ in graph.astream(initial_state, config=cfg, stream_mode="updates"):
                pass
        except asyncio.CancelledError:
            db.save_run(
                run_id=run_id,
                status="failed",
                created_at=time.time(),
                config_json=json.dumps(redact_data(config)),
                stop_reason="cancelled",
                db_path=db_path,
            )
            raise
        except Exception as ex:
            db.save_run(
                run_id=run_id,
                status="failed",
                created_at=time.time(),
                config_json=json.dumps(redact_data(config)),
                stop_reason=str(ex),
                db_path=db_path,
            )

    t = asyncio.create_task(_run_task())
    if not hasattr(request.app.state, "tasks"):
        request.app.state.tasks = {}
    request.app.state.tasks[run_id] = t

    return CreateRunResponse(run_id=run_id, status="running")


@router.get("/runs/{run_id}", response_model=RunStatusResponse)
async def get_run_status(run_id: str, request: Request):
    graph = request.app.state.graph
    run_row = await _load_run(request, run_id)

    # Check state snapshot from checkpointer
    snap = None
    try:
        snap = await graph.aget_state({"configurable": {"thread_id": run_id}})
    except Exception:
        pass

    if not run_row and (not snap or not snap.values):
        raise HTTPException(status_code=404, detail="Run not found")

    status_val = run_row.get("status") if run_row else "running"
    stop_reason = run_row.get("stop_reason") if run_row else None
    current_task = None
    budget_used = {}

    if snap and snap.values:
        # Check if awaiting input
        if snap.tasks and any(t.interrupts for t in snap.tasks):
            status_val = "awaiting_input"
        elif run_row and run_row.get("status") in FINISHED:
            status_val = run_row["status"]
        else:
            status_val = snap.values.get("status", status_val)
        if not stop_reason:
            stop_reason = snap.values.get("stop_reason")
        current_task = snap.values.get("current_task_id")
        b = snap.values.get("budget")
        if b:
            budget_used = {
                "steps_used": b.steps_used,
                "tool_calls_used": b.tool_calls_used,
                "replans_used": b.replans_used,
            }

    return RunStatusResponse(
        run_id=run_id,
        status=status_val,
        budget_used=budget_used,
        current_task=current_task,
        stop_reason=stop_reason,
    )


@router.get("/runs/{run_id}/state")
async def get_run_state(run_id: str, request: Request):
    graph = request.app.state.graph
    await _load_run(request, run_id)
    try:
        snap = await graph.aget_state({"configurable": {"thread_id": run_id}})
        if not snap or not snap.values:
            raise HTTPException(status_code=404, detail="Run state not found")
        return redact_data(dict(snap.values))
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(status_code=404, detail=f"Run not found: {ex}")


@router.get("/runs/{run_id}/trace")
async def get_run_trace(run_id: str, request: Request):
    db_path = _get_db_path(request)
    decisions = db.get_decisions(run_id, db_path=db_path)
    if not decisions:
        # Check if run exists
        run_row = db.get_run(run_id, db_path=db_path)
        if not run_row:
            raise HTTPException(status_code=404, detail="Run not found")
    return redact_data(decisions)


@router.get("/runs/{run_id}/events")
async def get_run_events(run_id: str, request: Request):
    db_path = _get_db_path(request)
    run_row = db.get_run(run_id, db_path=db_path)
    if not run_row:
        raise HTTPException(status_code=404, detail="Run not found")

    async def event_generator():
        seen_keys = set()
        # Follow the run until it ends, however long that takes, or until the client leaves
        while not await request.is_disconnected():
            decisions = db.get_decisions(run_id, db_path=db_path)
            for d in decisions:
                key = (d["step"], d["node"], d["decision"], d["ts"])
                if key not in seen_keys:
                    seen_keys.add(key)
                    payload = json.dumps(redact_data(d))
                    yield f"data: {payload}\n\n"
            current_run = db.get_run(run_id, db_path=db_path)
            if current_run and current_run["status"] in FINISHED:
                # Deliver any final remaining decisions before breaking
                decisions = db.get_decisions(run_id, db_path=db_path)
                for d in decisions:
                    key = (d["step"], d["node"], d["decision"], d["ts"])
                    if key not in seen_keys:
                        seen_keys.add(key)
                        payload = json.dumps(redact_data(d))
                        yield f"data: {payload}\n\n"
                break
            await asyncio.sleep(0.25)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/runs/{run_id}/documents", status_code=status.HTTP_201_CREATED, response_model=DocumentUploadResponse)
async def upload_document(run_id: str, request: Request, file: UploadFile = File(...)):
    filename = file.filename or "document.txt"
    ext = Path(filename).suffix.lower()
    if ext not in (".md", ".txt", ".pdf", ".docx"):
        raise HTTPException(status_code=415, detail=f"Unsupported document media type: {ext}")

    content = await file.read()
    chroma_dir = _get_chroma_path(request)

    # Save to temp file and parse chunks
    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        chunks = ingest_document_chunks(tmp_path)
        index_spec_chunks(run_id=run_id, chunks=chunks, persist_dir=chroma_dir)
        return DocumentUploadResponse(
            run_id=run_id,
            filename=filename,
            chunks_ingested=len(chunks),
        )
    except ValueError as ex:
        raise HTTPException(status_code=422, detail=str(ex))
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@router.post("/runs/{run_id}/resume", response_model=ResumeResponse)
async def resume_run(run_id: str, req: ResumeRequest, request: Request):
    graph = request.app.state.graph
    db_path = _get_db_path(request)
    await _load_run(request, run_id)

    snap = None
    try:
        snap = await graph.aget_state({"configurable": {"thread_id": run_id}})
    except Exception:
        pass

    if not snap or not snap.values:
        raise HTTPException(status_code=404, detail="Run not found")

    is_paused = (snap.tasks and any(t.interrupts for t in snap.tasks)) or snap.values.get("status") == "awaiting_input"
    if not is_paused:
        raise HTTPException(status_code=409, detail="Run is not paused awaiting input")

    budget = snap.values.get("budget") or Budget()
    cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": budget.max_steps * 3 + 20}
    config_json = json.dumps(redact_data(snap.values.get("config") or {}))
    cmd = Command(resume=req.answer)

    async def _resume_task():
        try:
            async for _ in graph.astream(cmd, config=cfg, stream_mode="updates"):
                pass
        except Exception as ex:
            db.save_run(
                run_id=run_id,
                status="failed",
                created_at=time.time(),
                config_json=config_json,
                stop_reason=str(ex),
                db_path=db_path,
            )

    t = asyncio.create_task(_resume_task())
    if not hasattr(request.app.state, "tasks"):
        request.app.state.tasks = {}
    request.app.state.tasks[run_id] = t

    return ResumeResponse(run_id=run_id, status="running")


@router.get("/runs/{run_id}/report")
async def get_run_report(run_id: str, request: Request, format: str = Query("md")):
    db_path = _get_db_path(request)
    graph = request.app.state.graph

    run_row = await _load_run(request, run_id)

    # Check status: if running or awaiting_input return 409
    snap = None
    try:
        snap = await graph.aget_state({"configurable": {"thread_id": run_id}})
    except Exception:
        pass

    if not run_row and not snap:
        raise HTTPException(status_code=404, detail="Run not found")

    status_val = snap.values.get("status") if (snap and snap.values) else (run_row.get("status") if run_row else None)
    if run_row and run_row["status"] in FINISHED:
        status_val = run_row["status"]  # the last snapshot can lag behind, or never catch up if cancelled
    if status_val in ("running", "awaiting_input"):
        raise HTTPException(status_code=409, detail="Report not ready while run is in progress")

    rep = db.get_report(run_id, db_path=db_path)
    if rep:
        if format == "json":
            return json.loads(rep["json"])
        return Response(content=rep["markdown"], media_type="text/markdown")

    # Check file fallback in data/reports
    md_file = Path(os.environ.get("REPORTS_DIR", "data/reports")) / f"{run_id}.md"
    js_file = Path(os.environ.get("REPORTS_DIR", "data/reports")) / f"{run_id}.json"
    if md_file.exists():
        if format == "json" and js_file.exists():
            return json.loads(js_file.read_text(encoding="utf-8"))
        return Response(content=md_file.read_text(encoding="utf-8"), media_type="text/markdown")

    raise HTTPException(status_code=404, detail="Report not found")


@router.delete("/runs/{run_id}", response_model=CancelRunResponse)
async def cancel_run(run_id: str, request: Request):
    db_path = _get_db_path(request)
    tasks = getattr(request.app.state, "tasks", {})
    t = tasks.get(run_id)

    run_row = db.get_run(run_id, db_path=db_path)
    if not t and not run_row:
        raise HTTPException(status_code=404, detail="Run not found")

    if run_row and run_row["status"] in FINISHED:
        raise HTTPException(status_code=409, detail="Run has already finished")

    if t and not t.done():
        t.cancel()

    db.save_run(
        run_id=run_id,
        status="failed",
        created_at=time.time(),
        config_json=run_row["config_json"] if run_row else "{}",
        stop_reason="cancelled",
        db_path=db_path,
    )

    return CancelRunResponse(run_id=run_id, status="failed", stop_reason="cancelled")
