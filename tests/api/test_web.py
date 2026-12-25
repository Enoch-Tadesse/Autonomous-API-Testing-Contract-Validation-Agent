"""The website must keep visitors' secrets private, reach only what it may and report honestly."""
from __future__ import annotations
import asyncio
import json
import logging
from pathlib import Path

import httpx
import pytest
import respx
import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from httpx import ASGITransport
from langchain_core.language_models import FakeListChatModel

from app.agent import llm as agent_llm
from app.agent.graph import default_llm_factory
from app.agent.llm import GEMINI_API, KeyRejected, VisitorLLM, check_gemini_key, visitor_llm
from app.api import web
from app.main import app
from app.tools import http_request, public_transport
from app.tools.public_transport import NotPublic, PublicTransport, is_public
from eval.run_eval import MockChatModel
from target_api.bugs import BUGS, bugs_in_kitchen, kitchen_for
from target_api.main import app as restaurant_api, state as restaurant_state

KEY = "visitor-private-key-0123456789"
TOKEN = "shop-private-token-42"
SHOP_CONTRACT = Path("tests/fixtures/shop_openapi.yaml").read_text()
SHOP_ENDPOINTS = ["GET /products", "GET /products/{pid}", "GET /me", "GET /search"]


@pytest.fixture
async def site(monkeypatch, tmp_path):
    async def accept(key):
        return None

    for name in ("MAX_STEPS", "MAX_TOOL_CALLS", "MAX_WALL_CLOCK_S", "MAX_RETRIES_PER_TOOL"):
        monkeypatch.delenv(f"DEFAULT_{name}", raising=False)
    for name in ("PUBLIC_URL", "RENDER_EXTERNAL_URL", "PUBLIC_SITE", "MAX_WEB_RUNS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(web, "check_gemini_key", accept)
    monkeypatch.setattr(http_request, "_test_client", None)
    monkeypatch.setitem(restaurant_state, "bugs", set())
    monkeypatch.setitem(restaurant_state, "faults", set())
    monkeypatch.setattr(restaurant_api.state, "bugs", set(), raising=False)
    monkeypatch.setattr(restaurant_api.state, "faults", set(), raising=False)
    monkeypatch.setattr(app.state, "web_runs", {}, raising=False)
    monkeypatch.setattr(app.state, "_graph_lock", asyncio.Lock(), raising=False)  # each test has its own event loop
    monkeypatch.setattr(app.state, "llm_factory", MockChatModel, raising=False)
    monkeypatch.setattr(app.state, "db_path", str(tmp_path / "app.sqlite"), raising=False)
    monkeypatch.setattr(app.state, "checkpoints_path", str(tmp_path / "checkpoints.sqlite"), raising=False)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://demo.test", timeout=60) as client:
        yield client


async def start(site, *bugs):
    response = await site.post("/web/runs/demo", json={"bugs": bugs}, headers={"X-Gemini-Key": KEY})
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


async def messages(site, run_id, **headers):
    body = (await site.get(f"/web/runs/{run_id}/events", headers=headers)).text
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]


async def test_simultaneous_runs_keep_their_own_bugs(site):
    all_bugs, none, one = await asyncio.gather(start(site, *BUGS), start(site), start(site, "BUG_LAT_RANGE"))
    done = [(await messages(site, run_id))[-1] for run_id in (all_bugs, none, one)]
    assert done[0]["score"] == [{"bug": bug, "result": "confirmed"} for bug in BUGS]
    assert done[2]["score"] == [{"bug": "BUG_LAT_RANGE", "result": "confirmed"}]
    clean = await messages(site, none)
    assert clean[-1]["status"] == "complete" and not [m for m in clean if m["type"] == "finding"]


async def test_reproduction_command_works_on_the_site(site):
    log = await messages(site, await start(site, "BUG_RADIUS_MIN"))
    repro = [m for m in log if m["type"] == "finding"][-1]["repro"][0]
    url = repro.split("'")[1]
    assert url.startswith("http://demo.test/demo-api/kitchen-1/")
    assert (await site.get(url)).status_code == 200
    assert (await site.get(url.replace("kitchen-1", "kitchen-0"))).status_code == 400


async def test_the_model_is_not_told_which_bugs_are_hidden(site):
    prompts = []

    class Recorder(MockChatModel):
        def with_structured_output(self, schema):
            model = super().with_structured_output(schema)

            class Record:
                async def ainvoke(self, prompt):
                    prompts.append((schema.__name__, str(prompt)))
                    return await model.ainvoke(prompt)
            return Record()

    app.state.llm_factory = Recorder
    await messages(site, await start(site, "BUG_RADIUS_MIN"))
    clean_from = len(prompts)
    await messages(site, await start(site))
    # The first prompt orders the tests. It must be the same whether or not a bug is hidden.
    buggy, clean = prompts[0][1], prompts[clean_from][1]
    assert buggy.replace("kitchen-1", "kitchen-0") == clean
    assert not [text for _, text in prompts if "BUG_" in text or "radius-min" in text]


async def test_open_endpoint_is_reproduced_without_a_token(site):
    log = await messages(site, await start(site, "BUG_AUTH_BYPASS"))
    repro = [m for m in log if m["type"] == "finding"][-1]["repro"]
    assert len(repro) == 1 and "Authorization" not in repro[0]


async def test_key_is_used_for_the_model_and_kept_nowhere(site, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("GEMINI_API_KEY", "server-key")
    monkeypatch.setenv("AGENT_MODEL", "anthropic:some-model")
    used = []

    def fake_init(model, **kwargs):
        used.append((model, kwargs["api_key"]))
        return MockChatModel()

    monkeypatch.setattr(agent_llm, "init_chat_model", fake_init)
    app.state.llm_factory = default_llm_factory
    run_id = await start(site, "BUG_RADIUS_MIN")
    log = await messages(site, run_id)

    assert log[-1]["status"] == "complete"
    assert set(used) == {(agent_llm.DEFAULT_MODEL, KEY)}
    assert len(used) == 1 + web.RUN_CONFIG["max_semantic_reviews"] + 1  # order, reviews, summary
    assert visitor_llm.get() is None
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert files and not [path for path in files if KEY.encode() in path.read_bytes()]
    trace = (await site.get(f"/runs/{run_id}/trace")).text
    assert KEY not in json.dumps(log) + caplog.text + trace + str(app.state.web_runs[run_id].messages)


@pytest.mark.parametrize("key", ["", "short", "has space inside the key value"])
async def test_a_usable_key_is_required(site, key):
    response = await site.post("/web/runs/demo", json={"bugs": []}, headers={"X-Gemini-Key": key})
    assert response.status_code == 401
    assert not app.state.web_runs


@pytest.mark.parametrize("status, text", [
    (400, "rejected"), (403, "isn't allowed"), (404, "can't use the model"), (429, "quota"), (503, "isn't available"),
])
async def test_rejected_keys_are_explained(status, text):
    with respx.mock(base_url=GEMINI_API) as google:
        route = google.get(url__startswith=f"{GEMINI_API}/models/").respond(status)
        with pytest.raises(KeyRejected, match=text):
            await check_gemini_key(KEY)
        request = route.calls.last.request
        assert request.headers["x-goog-api-key"] == KEY and KEY not in str(request.url)
        route.respond(200)
        await check_gemini_key(KEY)


async def test_model_calls_and_failures_are_counted():
    llm = VisitorLLM(KEY)
    await FakeListChatModel(responses=["ok"], callbacks=[llm]).ainvoke("hi")
    assert (llm.calls, llm.failures, llm.problem) == (1, 0, None)

    class Exhausted(FakeListChatModel):
        def _call(self, *args, **kwargs):
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

    for _ in range(agent_llm.MAX_CONSECUTIVE_FAILURES):
        with pytest.raises(RuntimeError):
            await Exhausted(responses=["x"], callbacks=[llm]).ainvoke("hi")
    assert (llm.calls, llm.failures) == (4, 3) and "quota" in llm.problem
    with pytest.raises(RuntimeError, match="continues without it"):
        llm.build()
    assert KEY not in repr(llm)


async def test_demo_api_hides_admin_and_unknown_bugs(site):
    assert (await site.post("/demo-api/kitchen-0/__admin/reset")).status_code == 404
    for name in ("made-up", "kitchen-64", "kitchen-"):
        assert (await site.get(f"/demo-api/{name}/v1/favorites")).status_code == 404
    slow = await site.get("/demo-api/kitchen-0/v1/restaurants/rest_000", headers={"X-Fault": "FAULT_EMPTY_200"})
    assert slow.json()["id"] == "rest_000"
    assert bugs_in_kitchen(kitchen_for(BUGS)) == list(BUGS)


async def test_limits_cancelling_and_reconnecting(site, monkeypatch):
    class Stuck(MockChatModel):
        def with_structured_output(self, schema):
            class Wait:
                async def ainvoke(self, *args):
                    await asyncio.sleep(60)
            return Wait()

    monkeypatch.setenv("MAX_WEB_RUNS", "1")
    app.state.llm_factory = Stuck
    run_id = await start(site)
    busy = await site.post("/web/runs/demo", json={"bugs": []}, headers={"X-Gemini-Key": KEY})
    assert busy.status_code == 429
    assert (await site.delete(f"/runs/{run_id}")).status_code == 200
    log = await messages(site, run_id)
    assert (log[-1]["status"], log[-1]["stop_reason"]) == ("failed", "cancelled")

    app.state.llm_factory = MockChatModel
    run_id = await start(site)
    log = await messages(site, run_id)
    assert await messages(site, run_id, **{"Last-Event-ID": "4"}) == log[5:]


# ---------- A visitor's own API ----------

shop = FastAPI()
shop_requests = []


@shop.middleware("http")
async def record(request, call_next):
    shop_requests.append((request.method, request.url.path, request.headers.get("x-shop-key")))
    return await call_next(request)


@shop.get("/shop/products")
def products(limit: int = 10, offset: int = 0):  # sends the price as text and accepts any limit and offset
    items = [{"id": i, "price": str(9.5 * i), "parent": None} for i in range(1, 31)]
    return {"items": items[offset:offset + limit], "count": 30}


@shop.get("/shop/products/{pid}")
def product(pid: str):
    if not pid.isdigit():
        raise HTTPException(400)
    if int(pid) != 7:
        raise HTTPException(404)
    return {"id": 7, "price": 66.5, "parent": {"id": 1, "price": 9.5}}


@shop.get("/shop/me")
def me(x_shop_key: str | None = Header(None)):  # never checks the key
    return {"name": "Ada"}


@shop.get("/shop/search")
def search(q: str | None = None):  # crashes without q
    return JSONResponse({"items": []}, 200 if q else 500)


@pytest.fixture
async def shop_address():
    shop_requests.clear()
    server = uvicorn.Server(uvicorn.Config(shop, port=0, log_level="critical", lifespan="off"))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/shop"
    server.should_exit = True
    await serving


def custom(running_at, **changes):
    return {"contract": SHOP_CONTRACT, "address": running_at, "endpoints": SHOP_ENDPOINTS, "examples": {"pid": "7"},
            "token": TOKEN, "permitted": True, **changes}


async def start_own(site, body):
    return await site.post("/web/runs/custom", json=body, headers={"X-Gemini-Key": KEY})


async def test_finds_the_bugs_of_an_api_it_has_never_seen(site, shop_address, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    response = await start_own(site, custom(shop_address, endpoints=[*SHOP_ENDPOINTS, "DELETE /products/{pid}"]))
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    log = await messages(site, run_id)

    assert log[-1]["status"] == "complete" and log[-1]["score"] is None
    found = {m["id"]: m for m in log if m["type"] == "finding" and m["status"] != "inconclusive"}.values()
    assert {(m["endpoint"], m["classification"], m["parameter"]) for m in found} == {
        ("/products", "schema_mismatch", None), ("/products", "contract_violation", "limit"),
        ("/products", "contract_violation", "offset"), ("/search", "server_error", None), ("/me", "auth_defect", None),
    }
    assert {m["status"] for m in found} == {"confirmed"}

    assert {method for method, _, _ in shop_requests} == {"GET"}, "Must not change data without permission"
    assert TOKEN in {key for _, _, key in shop_requests}, "The token belongs in the header that the contract names"
    report = (await site.get(f"/runs/{run_id}/report", params={"format": "json"})).text
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    for secret in (TOKEN, KEY):
        assert secret not in json.dumps(log) + report + caplog.text
        assert files and not [path for path in files if secret.encode() in path.read_bytes()]


async def test_made_up_ids_cause_no_false_alarm(site, shop_address):
    response = await start_own(site, custom(shop_address, endpoints=["GET /products/{pid}"], examples={}))
    log = await messages(site, response.json()["run_id"])
    assert log[-1]["status"] == "complete"
    assert not [m for m in log if m["type"] == "finding" and m["status"] != "inconclusive"]


async def test_contract_preview_sends_nothing(site, shop_address):
    body = {"contract": SHOP_CONTRACT.replace("https://shop.example/shop", shop_address)}
    preview = (await site.post("/web/contract", json=body)).json()
    assert (preview["title"], preview["version"], preview["address"]) == ("Corner Shop", "2025-01-02", shop_address)
    assert [(e["name"], e["tests"] > 0) for e in preview["endpoints"]] == [
        ("GET /products", True), ("GET /products/{pid}", True), ("DELETE /products/{pid}", False), ("GET /me", True),
        ("GET /search", True),
    ]
    assert preview["needs_token"] and [e["name"] for e in preview["missing_examples"]] == ["pid"]
    assert not shop_requests


@pytest.mark.parametrize("changes, field", [
    ({"permitted": False}, "permitted"), ({"address": "localhost:80"}, "address"), ({"token": "naïve"}, "token"),
    ({"address": "http://user:pw@shop.example"}, "address"), ({"address": "http://127.0.0.1:1"}, "address"),
    ({"contract": "swagger: '2.0'"}, "contract"), ({"endpoints": ["GET /nothing"]}, "endpoints"),
])
async def test_problems_are_shown_next_to_their_field(site, changes, field):
    response = await start_own(site, custom("http://127.0.0.1:1", **changes))
    assert response.status_code == 422 and response.json()["detail"]["field"] == field
    assert not app.state.web_runs


async def test_oversized_uploads_are_refused(site):
    response = await site.post("/web/contract", json={"contract": "x" * (web.MAX_CONTRACT_BYTES * 2)})
    assert response.status_code == 413


async def test_too_many_tests_are_refused(site, monkeypatch):
    monkeypatch.setattr(web, "MAX_TESTS", 5)
    response = await start_own(site, custom("http://127.0.0.1:1"))
    assert response.status_code == 422 and "Choose fewer endpoints" in response.json()["detail"]["message"]


# ---------- A server that strangers can reach ----------

async def test_public_site_only_offers_the_website(site, monkeypatch):
    monkeypatch.setenv("PUBLIC_SITE", "1")
    assert (await site.post("/runs", json={"spec": "{}", "base_url": "http://internal"})).status_code == 403
    assert (await site.post("/runs/run_1/resume", json={"answer": "x"})).status_code == 403
    assert (await site.post("/runs/run_1/documents", files={"file": ("a.txt", b"x")})).status_code == 403
    assert (await messages(site, await start(site)))[-1]["status"] == "complete"


async def test_public_site_stays_out_of_private_networks(site, monkeypatch, shop_address):
    monkeypatch.setenv("PUBLIC_SITE", "1")
    response = await start_own(site, custom(shop_address))
    assert response.status_code == 422 and "public internet" in response.json()["detail"]["message"]
    assert not shop_requests and not app.state.web_runs


async def test_public_run_is_blocked_when_a_name_moves_to_a_private_address(site, monkeypatch, shop_address):
    """The address check passes, and the name points into the private network afterwards."""
    async def looks_fine(address):
        return address

    monkeypatch.setenv("PUBLIC_SITE", "1")
    monkeypatch.setattr(web, "_check_address", looks_fine)
    run_id = (await start_own(site, custom(shop_address, endpoints=["GET /search"]))).json()["run_id"]
    log = await messages(site, run_id)
    assert not shop_requests
    assert not [m for m in log if m["type"] == "finding" and m["status"] != "inconclusive"]


@pytest.mark.parametrize("address, public", [
    ("8.8.8.8", True), ("2606:4700::1111", True), ("127.0.0.1", False), ("10.1.2.3", False), ("192.168.1.1", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False), ("::1", False),
    ("fd00::1", False), ("fe80::1", False), ("::ffff:127.0.0.1", False), ("64:ff9b::7f00:1", False),
    ("2002:7f00:1::", False),
])
def test_public_addresses(address, public):
    assert is_public(address) is public


async def test_public_transport_connects_to_the_address_it_checked(monkeypatch):
    seen = []

    class Inner(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            seen.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
            return httpx.Response(200, stream=httpx.ByteStream(b"x" * 100))

    async def resolve(host, port):
        return {"api.example": ["93.184.215.14"], "mixed.example": ["93.184.215.14", "10.0.0.1"]}[host]

    monkeypatch.setattr(public_transport, "resolve_host", resolve)
    transport = PublicTransport()
    transport._inner = Inner()
    async with httpx.AsyncClient(transport=transport) as client:
        assert (await client.get("https://api.example/v1")).status_code == 200
        with pytest.raises(NotPublic):
            await client.get("https://mixed.example/")
        monkeypatch.setattr(public_transport, "MAX_RESPONSE_BYTES", 50)
        with pytest.raises(httpx.ReadError, match="too large"):
            await client.get("https://api.example/v1")
    assert seen == [("93.184.215.14", "api.example", "api.example")] * 2


async def test_page_loads_with_its_plan(site):
    for path in ("/", "/demo", "/live"):
        page = await site.get(path)
        assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]
    for name in ("app.js", "style.css", "archivo.woff2", "icon.svg"):
        assert (await site.get(f"/static/{name}")).status_code == 200
    config = (await site.get("/web/config")).json()["demo"]
    assert len(config["tests"]) == 48 and {bug["id"] for bug in config["bugs"]} == set(BUGS)
    assert (await site.get("/web/demo-contract")).text.startswith("openapi")
