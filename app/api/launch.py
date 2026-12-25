"""Start an agent run in the background."""
from __future__ import annotations
import asyncio
import json
import os
import time
import uuid
from typing import Any, Callable, Dict, Optional

from fastapi import FastAPI

from app import db
from app.agent.state import AgentState, Budget
from app.validation.redact import redact_data


def is_public_site() -> bool:
    """Whether strangers can reach this server."""
    return os.environ.get("PUBLIC_SITE", "").lower() in ("1", "true", "yes")


def launch_run(
    app: FastAPI,
    *,
    spec: Dict[str, Any],
    base_url: str,
    config: Dict[str, Any],
    db_path: str,
    docs: Optional[str] = None,
    postman: Optional[Dict[str, Any]] = None,
    source_path: Optional[str] = None,
    on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
    graph: Any = None,
) -> str:
    """Start the run and return its ID. on_update receives what each agent step changed."""
    run_id = f"run_{uuid.uuid4().hex[:16]}"
    config = {**config, "base_url": base_url, "db_path": db_path}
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
        "base_url": base_url,
        "config": config,
        "spec": spec,
        "source_path": source_path,
        "doc_text": docs,
        "postman": postman,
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

    def save(status: str, stop_reason: Optional[str] = None) -> None:
        db.save_run(
            run_id=run_id,
            status=status,
            created_at=time.time(),
            config_json=json.dumps(redact_data(config)),
            stop_reason=stop_reason,
            db_path=db_path,
        )

    save("running")
    graph = graph or app.state.graph
    cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": b.max_steps * 3 + 20}

    async def _run_task():
        try:
            async for update in graph.astream(initial_state, config=cfg, stream_mode="updates"):
                if on_update:
                    on_update(update)
        except asyncio.CancelledError:
            save("failed", "cancelled")
            raise
        except Exception as ex:
            save("failed", str(ex))

    if not hasattr(app.state, "tasks"):
        app.state.tasks = {}
    app.state.tasks[run_id] = asyncio.create_task(_run_task())
    return run_id
