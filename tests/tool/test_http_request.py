import asyncio
import pytest
import respx
import httpx
from app.tools.http_request import execute_http_request, HttpRequestArgs, HttpGateState


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_success():
    respx.get("http://localhost:9000/v1/restaurants/nearby").mock(
        return_value=httpx.Response(200, json={"items": [{"id": "rest_001"}]})
    )

    args = HttpRequestArgs(
        method="GET",
        url="http://localhost:9000/v1/restaurants/nearby",
        query={"lat": 37.77, "lng": -122.41},
    )
    gate = HttpGateState(base_url="http://localhost:9000")
    result = await execute_http_request(args, gate=gate)

    assert result.status == "ok"
    assert result.response["status"] == 200
    assert "items" in result.response["body"]


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_timeout():
    respx.get("http://localhost:9000/v1/restaurants/nearby").mock(
        side_effect=httpx.ReadTimeout("Request timed out")
    )

    args = HttpRequestArgs(
        method="GET",
        url="http://localhost:9000/v1/restaurants/nearby",
    )
    gate = HttpGateState(base_url="http://localhost:9000")
    result = await execute_http_request(args, gate=gate)

    assert result.status == "timeout"
    assert "timeout" in (result.error or "").lower()


@pytest.mark.tool
@pytest.mark.asyncio
async def test_http_request_base_url_outside_allowlist_blocked():
    args = HttpRequestArgs(
        method="GET",
        url="http://malicious-external-host.com/v1/leak",
    )
    gate = HttpGateState(base_url="http://localhost:9000")
    result = await execute_http_request(args, gate=gate)

    assert result.status == "blocked"
    assert "allowlist" in (result.error or "").lower()


@pytest.mark.tool
@pytest.mark.asyncio
async def test_http_request_mutating_without_allow_mutating_blocked():
    args = HttpRequestArgs(
        method="POST",
        url="http://localhost:9000/v1/favorites",
        body={"restaurant_id": "rest_001"},
    )
    # allow_mutating is False
    gate = HttpGateState(base_url="http://localhost:9000", allow_mutating=False)
    result = await execute_http_request(args, gate=gate)

    assert result.status == "blocked"
    assert "mutating" in (result.error or "").lower()


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_mutating_with_allow_mutating_allowed():
    respx.post("http://localhost:9000/v1/favorites").mock(
        return_value=httpx.Response(201, json={"status": "created"})
    )
    args = HttpRequestArgs(
        method="POST",
        url="http://localhost:9000/v1/favorites",
        body={"restaurant_id": "rest_001"},
    )
    gate = HttpGateState(base_url="http://localhost:9000", allow_mutating=True)
    result = await execute_http_request(args, gate=gate)

    assert result.status == "ok"
    assert result.response["status"] == 201


@pytest.mark.tool
@pytest.mark.asyncio
async def test_http_request_endpoint_call_cap():
    gate = HttpGateState(base_url="http://localhost:9000")
    endpoint_key = "GET /v1/restaurants/nearby"
    gate.call_counts[endpoint_key] = 25  # already at limit

    args = HttpRequestArgs(
        method="GET",
        url="http://localhost:9000/v1/restaurants/nearby",
    )
    result = await execute_http_request(args, gate=gate)
    assert result.status == "blocked"
    assert "call limit" in (result.error or "").lower() or "25" in (result.error or "")


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_body_truncation():
    # Large 20 KB response
    large_text = "x" * 20000
    respx.get("http://localhost:9000/v1/big").mock(
        return_value=httpx.Response(200, text=large_text, headers={"content-type": "text/plain"})
    )
    args = HttpRequestArgs(method="GET", url="http://localhost:9000/v1/big")
    gate = HttpGateState(base_url="http://localhost:9000")
    result = await execute_http_request(args, gate=gate)

    assert result.status == "ok"
    # Body must be truncated to at most 8 KB (8192 bytes/chars)
    assert len(str(result.response["body"])) <= 8192 + 100


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_redacts_secrets_in_stored_request():
    secret_token = "Bearer my_super_secret_token_12345"
    respx.get("http://localhost:9000/v1/auth").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    args = HttpRequestArgs(
        method="GET",
        url="http://localhost:9000/v1/auth",
        headers={"Authorization": secret_token},
    )
    gate = HttpGateState(base_url="http://localhost:9000")
    result = await execute_http_request(args, gate=gate)

    assert result.status == "ok"
    assert secret_token not in str(result.request)
    assert "my_super_secret_token_12345" not in str(result.request)


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_dict_truncation():
    large_dict = {"data": "y" * 300_000}
    respx.get("http://localhost:9000/v1/bigjson").mock(
        return_value=httpx.Response(200, json=large_dict)
    )
    args = HttpRequestArgs(method="GET", url="http://localhost:9000/v1/bigjson")
    gate = HttpGateState(base_url="http://localhost:9000")
    result = await execute_http_request(args, gate=gate)

    assert result.status == "ok"
    assert "[TRUNCATED]" in str(result.response["body"])
    assert result.response["truncated"] is True


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_keeps_ordinary_json_whole():
    """A 10 KB document must stay parseable, or a valid response looks like a schema defect."""
    document = {"data": "y" * 10_000}
    respx.get("http://localhost:9000/v1/json").mock(return_value=httpx.Response(200, json=document))
    args = HttpRequestArgs(method="GET", url="http://localhost:9000/v1/json")
    result = await execute_http_request(args, gate=HttpGateState(base_url="http://localhost:9000"))

    assert result.response["body"] == document
    assert result.response["truncated"] is False


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_http_request_general_error():
    respx.get("http://localhost:9000/v1/err").mock(
        side_effect=RuntimeError("Network crash")
    )
    args = HttpRequestArgs(method="GET", url="http://localhost:9000/v1/err")
    gate = HttpGateState(base_url="http://localhost:9000")
    result = await execute_http_request(args, gate=gate)

    assert result.status == "tool_error"
    assert "Network crash" in result.error

