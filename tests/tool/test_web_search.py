import pytest
import respx
import httpx
from app.tools.web_search import execute_web_search, WebSearchArgs


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_web_search_success():
    respx.post("https://api.tavily.com/search").mock(
        return_value=httpx.Response(200, json={
            "results": [
                {"title": "RFC 9110", "url": "https://rfc-editor.org/rfc/rfc9110", "content": "HTTP Semantics"},
                {"title": "OpenAPI Spec", "url": "https://spec.openapis.org", "content": "OpenAPI Definition"}
            ]
        })
    )

    args = WebSearchArgs(query="RFC 9110 HTTP status 400 semantics", api_key="test_tavily_key")
    result = await execute_web_search(args)

    assert result.status == "ok"
    assert len(result.results) == 2
    assert result.results[0]["url"] == "https://rfc-editor.org/rfc/rfc9110"


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_web_search_429_maps_to_tool_error():
    respx.post("https://api.tavily.com/search").mock(
        return_value=httpx.Response(429, json={"error": "Rate limit exceeded"})
    )

    args = WebSearchArgs(query="test query", api_key="test_tavily_key")
    result = await execute_web_search(args)

    assert result.status == "tool_error"
    assert "429" in (result.error or "") or "rate limit" in (result.error or "").lower()


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_web_search_empty_maps_to_empty():
    respx.post("https://api.tavily.com/search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )

    args = WebSearchArgs(query="unmatched query xyz123456", api_key="test_tavily_key")
    result = await execute_web_search(args)

    assert result.status == "empty"
    assert len(result.results) == 0


@pytest.mark.tool
@pytest.mark.asyncio
async def test_web_search_missing_key(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    args = WebSearchArgs(query="test", api_key="")
    result = await execute_web_search(args)
    assert result.status == "tool_error"
    assert "Missing Tavily API key" in result.error


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_web_search_500():
    respx.post("https://api.tavily.com/search").mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )
    args = WebSearchArgs(query="test", api_key="key")
    result = await execute_web_search(args)
    assert result.status == "tool_error"
    assert "500" in result.error


@pytest.mark.tool
@pytest.mark.asyncio
@respx.mock
async def test_web_search_timeout():
    respx.post("https://api.tavily.com/search").mock(
        side_effect=httpx.ReadTimeout("Read timed out")
    )
    args = WebSearchArgs(query="test", api_key="key")
    result = await execute_web_search(args)
    assert result.status == "timeout"

