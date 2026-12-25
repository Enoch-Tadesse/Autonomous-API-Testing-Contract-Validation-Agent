from __future__ import annotations
import os
from contextlib import asynccontextmanager
from typing import Any, Callable, Optional
from fastapi import FastAPI, Request
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.agent.graph import build_graph, default_llm_factory
from app.api.routes import router as api_router
from app.api.web import add_website
from app import db


import asyncio

_graph_lock = asyncio.Lock()


async def ensure_graph(app: FastAPI):
    if not hasattr(app.state, "_graph_lock"):
        app.state._graph_lock = asyncio.Lock()

    async with app.state._graph_lock:
        if not hasattr(app.state, "tasks"):
            app.state.tasks = {}

        db_path = getattr(app.state, "db_path", "data/app.sqlite")
        ckpt_path = getattr(app.state, "checkpoints_path", "data/checkpoints.sqlite")
        db.init_db(db_path)

        llm_factory = getattr(app.state, "llm_factory", default_llm_factory)

        running_loop = asyncio.get_running_loop()
        current_loop = getattr(app.state, "_current_loop", None)
        current_ckpt = getattr(app.state, "_current_ckpt_path", None)
        current_llm = getattr(app.state, "_current_llm_factory", None)

        need_new_saver = (
            not hasattr(app.state, "saver")
            or app.state.saver is None
            or current_ckpt != ckpt_path
            or current_loop != running_loop
        )

        if need_new_saver:
            if hasattr(app.state, "_saver_ctx") and app.state._saver_ctx is not None:
                try:
                    await app.state._saver_ctx.__aexit__(None, None, None)
                except Exception:
                    pass
            saver_ctx = AsyncSqliteSaver.from_conn_string(ckpt_path)
            app.state._saver_ctx = saver_ctx
            app.state.saver = await saver_ctx.__aenter__()
            app.state._current_ckpt_path = ckpt_path
            app.state._current_loop = running_loop

        if (
            not hasattr(app.state, "graph")
            or app.state.graph is None
            or need_new_saver
            or current_llm != llm_factory
        ):
            app.state.graph = build_graph(checkpointer=app.state.saver, llm_factory=llm_factory)
            app.state._current_llm_factory = llm_factory

        return app.state.graph


@asynccontextmanager
async def lifespan(app: FastAPI):
    await ensure_graph(app)
    yield
    # Cleanup tasks on shutdown
    tasks = getattr(app.state, "tasks", {})
    for t in tasks.values():
        if not t.done():
            t.cancel()
    # Close saver
    if hasattr(app.state, "_saver_ctx") and app.state._saver_ctx is not None:
        try:
            await app.state._saver_ctx.__aexit__(None, None, None)
        except Exception:
            pass


app = FastAPI(title="Autonomous API Testing Agent", lifespan=lifespan)


@app.middleware("http")
async def ensure_state_middleware(request: Request, call_next):
    await ensure_graph(request.app)
    return await call_next(request)


app.include_router(api_router)
add_website(app)
