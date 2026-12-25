"""The website: watch the agent test a bundled API with bugs you chose, or your own API from its contract.

Runs use the visitor's own Gemini key, can only use the HTTP tool, and keep no checkpoints on disk.
"""
from __future__ import annotations
import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Set
from urllib.parse import urlsplit

import httpx
import yaml
from fastapi import APIRouter, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import target_api
from app import db
from app.agent.graph import build_graph, default_llm_factory
from app.agent.llm import KeyRejected, VisitorLLM, check_gemini_key, gemini_model_name, visitor_llm
from app.agent.planning import MUTATING_METHODS, skip_untestable
from app.api.launch import is_public_site, launch_run
from app.api.web_run import WebRun, test_message
from app.spec.contract import ContractError, read_contract, resolve_contract
from app.spec.parser import Endpoint, parse_openapi
from app.tools.generators import generate_subtasks
from app.tools.http_request import run_transport
from app.tools.public_transport import NotPublic, PublicTransport
from target_api.bugs import BUGS, bugs_in_kitchen, kitchen_for
from target_api.main import app as restaurant_api

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent.parent / "web"
SPEC_FILE = Path(target_api.__file__).parent / "openapi.yaml"
TARGET_PREFIX = "/demo-api"
KEPT_RUNS = 50
MAX_CONTRACT_BYTES = 2_000_000
MAX_TESTS = 120
KEY_PATTERN = re.compile(r"[\x21-\x7e]{20,200}")
RUN_CONFIG = {
    "allow_mutating": False,
    "allowed_tools": ["http_request"],  # contracts and responses are untrusted
    "max_semantic_reviews": 10,         # keeps a run within the free tier's requests per minute
    "max_wall_clock_s": 300,
    "max_steps": 400,
    "max_tool_calls": 200,
}
DEMO_CONFIG = {**RUN_CONFIG, "auth_token": "demo-token"}  # the bundled API accepts any bearer token
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-cache",
}

router = APIRouter(prefix="/web", tags=["website"])


def _problem(field: str, message: str, status: int = 422) -> HTTPException:
    """An error that the page shows next to the field it is about."""
    return HTTPException(status_code=status, detail={"field": field, "message": message})


# ---------- The bundled API ----------

async def buggy_restaurant_api(scope: Dict[str, Any], receive: Any, send: Any) -> None:
    """Serve the bundled API at /demo-api/kitchen-<number>/..., where the number says which bugs are on."""
    kitchen, _, rest = scope["path"].removeprefix(f"{TARGET_PREFIX}/").partition("/")
    bugs = bugs_in_kitchen(kitchen)
    if scope["type"] != "http" or bugs is None or rest.startswith("__admin"):
        await JSONResponse({"error": "not_found", "message": "Unknown demo API"}, status_code=404)(scope, receive, send)
        return
    headers = [(name, value) for name, value in scope["headers"] if name.lower() != b"x-fault"]
    path = f"/{rest}"
    await restaurant_api(
        {**scope, "path": path, "raw_path": path.encode(), "root_path": "", "headers": headers, "state": {"bugs": bugs}},
        receive,
        send,
    )


def _demo_contract() -> Dict[str, Any]:
    return yaml.safe_load(SPEC_FILE.read_text(encoding="utf-8"))


# ---------- A visitor's contract ----------

class ContractRequest(BaseModel):
    contract: str = Field(max_length=MAX_CONTRACT_BYTES)
    examples: Dict[str, str] = Field(default_factory=dict, max_length=100)
    allow_mutating: bool = False


class PreviewRequest(ContractRequest):
    has_token: bool = False


class StartCustom(ContractRequest):
    address: str = Field(max_length=500)
    endpoints: List[str] = Field(min_length=1, max_length=500)
    token: Optional[str] = Field(default=None, max_length=4000)
    permitted: bool = False


class StartDemo(BaseModel):
    bugs: List[str] = Field(default_factory=list, max_length=len(BUGS))


def _plan(contract: Dict[str, Any], config: Dict[str, Any]) -> tuple[List[Endpoint], List[Any]]:
    endpoints = parse_openapi(contract)
    tests = generate_subtasks(endpoints, config.get("auth_token"))
    skip_untestable(tests, config["allow_mutating"], config.get("auth_token"), endpoints)
    return endpoints, tests


def _coerce(text: str, schema: Dict[str, Any]) -> Any:
    try:
        return {"integer": int, "number": float}.get(schema.get("type"), str)(text)
    except ValueError:
        return text


def _load(body: ContractRequest, endpoints: Optional[Set[str]] = None) -> tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """Return the original document, the part to test, and the inputs that still need an example."""
    document = read_contract(body.contract)
    contract = resolve_contract(document, endpoints, drop_patterns=is_public_site())
    missing: Dict[str, Dict[str, Any]] = {}
    for path, operations in contract["paths"].items():
        for method in [m for m in operations if m in ("head", "options")]:
            del operations[method]  # they have no body to check
        for method, operation in operations.items():
            for parameter in operation["parameters"]:
                schema = parameter["schema"]
                given = "example" in parameter or "example" in schema or "default" in schema or schema.get("enum")
                needed = parameter.get("in") == "path" or (parameter.get("in") == "query" and parameter.get("required"))
                if given or not needed:
                    continue
                name = parameter["name"]
                missing.setdefault(name, {"name": name, "endpoints": []})["endpoints"].append(f"{method.upper()} {path}")
                if body.examples.get(name, "").strip():
                    parameter["example"] = _coerce(body.examples[name].strip(), schema)
    return document, contract, list(missing.values())


def _server_address(document: Dict[str, Any]) -> str:
    servers = document.get("servers")
    server = servers[0] if isinstance(servers, list) and servers and isinstance(servers[0], dict) else {}
    url = str(server.get("url", ""))
    for name, variable in (server.get("variables") or {}).items():
        url = url.replace(f"{{{name}}}", str((variable or {}).get("default", "")))
    return url if url.startswith(("http://", "https://")) else ""


def _preview(body: PreviewRequest) -> Dict[str, Any]:
    document, contract, missing = _load(body)
    config = {**RUN_CONFIG, "allow_mutating": body.allow_mutating and not is_public_site(),
              "auth_token": "given" if body.has_token else None}
    endpoints, tests = _plan(contract, config)
    if not tests:
        raise ContractError("This contract has no operations that the agent can test.")
    runnable: Dict[str, int] = {}
    for task in tests:
        runnable[task.endpoint] = runnable.get(task.endpoint, 0) + (task.status == "pending")
    info = document.get("info") if isinstance(document.get("info"), dict) else {}
    return {
        "title": str(info.get("title") or "Untitled API")[:120],
        "version": str(info.get("version") or "")[:40],
        "address": _server_address(document),
        "endpoints": [
            {"name": f"{e.method} {e.path}", "summary": e.summary, "tests": runnable.get(f"{e.method} {e.path}", 0),
             "mutating": e.method in MUTATING_METHODS}
            for e in endpoints
        ],
        "needs_token": any(e.security and e.auth.header for e in endpoints),
        "missing_examples": missing,
        "tests": [test_message(task) for task in tests],
    }


@router.post("/contract")
async def preview_contract(body: PreviewRequest) -> Dict[str, Any]:
    """Show what the agent would test. This needs no key and sends nothing to the API."""
    try:
        return await asyncio.to_thread(_preview, body)
    except ContractError as ex:
        raise _problem("contract", str(ex)) from None
    except Exception:
        logger.exception("Could not read an uploaded contract")
        raise _problem("contract", "This contract couldn't be read. Check it with an OpenAPI validator.") from None


async def _check_address(address: str) -> str:
    """Make sure that something answers there, so that a typo isn't reported as a broken API."""
    address = address.strip().rstrip("/")
    parts = urlsplit(address)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment or "@" in parts.netloc:
        raise _problem("address", "Enter the API's full address, such as https://api.example.com/v1")
    try:
        async with httpx.AsyncClient(timeout=10, transport=PublicTransport() if is_public_site() else None) as client:
            async with client.stream("GET", address):
                pass
    except NotPublic:
        raise _problem("address", "This website can only reach APIs on the public internet. "
                                  "To test one on your own computer, run this project there.") from None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        raise _problem("address", "Nothing answered at this address. Check it and make sure that the API is running.") from None
    return address


# ---------- Runs ----------

def _web_runs(app: FastAPI) -> Dict[str, WebRun]:
    if not hasattr(app.state, "web_runs"):
        app.state.web_runs = {}
    return app.state.web_runs


async def _check_key(header: str) -> str:
    key = header.strip()
    if not key:
        raise _problem("key", "Add your Gemini API key to start.", 401)
    if not KEY_PATTERN.fullmatch(key):
        raise _problem("key", "That doesn't look like a Gemini API key. Copy it again.", 401)
    try:
        await check_gemini_key(key)
    except KeyRejected as ex:
        raise _problem("key", str(ex), 401) from None
    return key


def _start(
    app: FastAPI, key: str, *, contract: Dict[str, Any], address: str, config: Dict[str, Any],
    transport: Optional[httpx.AsyncBaseTransport], bugs: Optional[List[str]] = None,
) -> str:
    """Launch a run. Nothing here waits, so simultaneous requests can't exceed the limit."""
    runs = _web_runs(app)
    if sum(not run.finished for run in runs.values()) >= int(os.environ.get("MAX_WEB_RUNS", 5)):
        raise _problem("start", "Too many inspections are running right now. Try again in a minute.", 429)
    llm = VisitorLLM(key)
    run = WebRun(llm, bugs)
    db_path = getattr(app.state, "db_path", "data/app.sqlite")

    # The run's task copies these context variables when it is created
    llm_token = visitor_llm.set(llm)
    transport_token = run_transport.set(transport)
    try:
        run_id = launch_run(
            app, spec=contract, base_url=address, config=config, db_path=db_path, on_update=run.on_update,
            # Checkpoints would write the visitor's token to disk, and these runs are never resumed
            graph=build_graph(checkpointer=None, llm_factory=getattr(app.state, "llm_factory", default_llm_factory)),
        )
    finally:
        visitor_llm.reset(llm_token)
        run_transport.reset(transport_token)

    runs[run_id] = run
    for old in [rid for rid, r in runs.items() if r.finished][:-KEPT_RUNS]:
        del runs[old]
        db.delete_run(old, db_path=db_path)
        for suffix in (".md", ".json"):
            (Path(os.environ.get("REPORTS_DIR", "data/reports")) / f"{old}{suffix}").unlink(missing_ok=True)
    run.task = asyncio.create_task(_finish(app, run_id, run, db_path))
    return run_id


async def _finish(app: FastAPI, run_id: str, run: WebRun, db_path: str) -> None:
    status, stop_reason = "failed", None
    try:
        await asyncio.wait({app.state.tasks[run_id]})
        row = db.get_run(run_id, db_path=db_path) or {}
        status, stop_reason = row.get("status", "failed"), row.get("stop_reason")
        if status == "failed" and stop_reason != "cancelled":
            logger.error("Website run %s failed: %s", run_id, stop_reason)
            stop_reason = None
    finally:
        run.finish(status, stop_reason)
        app.state.tasks.pop(run_id, None)


@router.get("/config")
async def site_config() -> Dict[str, Any]:
    contract = _demo_contract()
    _, tests = _plan(contract, DEMO_CONFIG)
    return {
        "public": is_public_site(),
        "model": gemini_model_name().partition(":")[2],
        "reviews": RUN_CONFIG["max_semantic_reviews"],
        "max_tests": MAX_TESTS,
        "max_bytes": MAX_CONTRACT_BYTES,
        "demo": {
            "bugs": [{"id": bug_id, "title": bug.title, "contract": bug.contract} for bug_id, bug in BUGS.items()],
            "endpoints": [
                {"name": f"{method.upper()} {path}", "summary": operation["summary"]}
                for path, operations in contract["paths"].items() for method, operation in operations.items()
            ],
            "tests": [test_message(task) for task in tests],
        },
    }


@router.get("/demo-contract")
async def demo_contract() -> Response:
    return Response(SPEC_FILE.read_text(encoding="utf-8"), media_type="text/plain")


@router.post("/runs/demo", status_code=202)
async def start_demo(body: StartDemo, request: Request, x_gemini_key: str = Header(default="")) -> Dict[str, str]:
    if any(bug not in BUGS for bug in body.bugs):
        raise _problem("start", "Unknown bug")
    bugs = [bug for bug in BUGS if bug in body.bugs]
    key = await _check_key(x_gemini_key)
    site = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or str(request.base_url)).rstrip("/")
    return {"run_id": _start(
        request.app, key, contract=_demo_contract(), address=f"{site}{TARGET_PREFIX}/{kitchen_for(bugs)}",
        config=dict(DEMO_CONFIG), transport=httpx.ASGITransport(app=buggy_restaurant_api), bugs=bugs,
    )}


@router.post("/runs/custom", status_code=202)
async def start_custom(body: StartCustom, request: Request, x_gemini_key: str = Header(default="")) -> Dict[str, str]:
    if not body.permitted:
        raise _problem("permitted", "Confirm that you're allowed to test this API.")
    token = (body.token or "").strip() or None
    if token and not re.fullmatch(r"[\x20-\x7e]+", token):
        raise _problem("token", "The token contains characters that can't be sent. Copy it again.")
    config = {**RUN_CONFIG, "allow_mutating": body.allow_mutating and not is_public_site()}
    if token:
        config["auth_token"] = re.sub(r"(?i)^bearer\s+", "", token)

    def prepare() -> tuple[Dict[str, Any], int]:
        _, contract, _ = _load(body, set(body.endpoints))
        return contract, sum(task.status == "pending" for task in _plan(contract, config)[1])

    try:
        contract, tests = await asyncio.to_thread(prepare)
    except ContractError as ex:
        raise _problem("contract", str(ex)) from None
    except Exception:
        logger.exception("Could not read an uploaded contract")
        raise _problem("contract", "This contract couldn't be read. Check it with an OpenAPI validator.") from None
    if not tests:
        raise _problem("endpoints", "None of the chosen endpoints can be tested yet. Add a token or choose others.")
    if tests > MAX_TESTS:
        raise _problem("endpoints", f"Choose fewer endpoints. One inspection can run {MAX_TESTS} tests, and this is {tests}.")

    key = await _check_key(x_gemini_key)
    address = await _check_address(body.address)
    return {"run_id": _start(
        request.app, key, contract=contract, address=address, config=config,
        transport=PublicTransport() if is_public_site() else None,
    )}


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, last_event_id: str = Header(default="")) -> StreamingResponse:
    run = _web_runs(request.app).get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    async def stream():
        position = int(last_event_id) + 1 if last_event_id.isdigit() else 0
        while not await request.is_disconnected():
            while position < len(run.messages):
                yield f"id: {position}\ndata: {json.dumps(run.messages[position], default=str)}\n\n"
                position += 1
            if run.finished:
                return
            await asyncio.sleep(0.1)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


def add_website(app: FastAPI) -> None:
    app.include_router(router)
    app.mount(TARGET_PREFIX, buggy_restaurant_api)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.middleware("http")
    async def limit_uploads(request: Request, call_next: Any) -> Response:
        if request.url.path.startswith("/web/") and request.method == "POST":
            length = request.headers.get("content-length", "")
            if not length.isdigit() or int(length) > MAX_CONTRACT_BYTES * 2:  # JSON encoding adds some bytes
                detail = {"field": "contract", "message": "This file is too large. The limit is 2 MB."}
                return JSONResponse({"detail": detail}, status_code=413)
        return await call_next(request)

    # One page, which shows the part that the address names
    @app.get("/", include_in_schema=False)
    @app.get("/demo", include_in_schema=False)
    @app.get("/live", include_in_schema=False)
    async def home() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers=PAGE_HEADERS)
