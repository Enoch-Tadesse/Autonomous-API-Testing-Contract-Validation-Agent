from __future__ import annotations
import os
from typing import Any, Dict, List, Optional
import httpx
from pydantic import BaseModel, Field


class WebSearchArgs(BaseModel):
    query: str
    api_key: Optional[str] = None
    max_results: int = 5


class WebSearchResult(BaseModel):
    status: str  # ok, empty, tool_error, blocked
    results: List[Dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None


async def execute_web_search(
    args: WebSearchArgs,
    timeout_s: float = 10.0,
) -> WebSearchResult:
    api_key = args.api_key or os.environ.get("TAVILY_API_KEY", "")
    if not api_key:
        return WebSearchResult(
            status="tool_error",
            error="Missing Tavily API key",
        )

    url = "https://api.tavily.com/search"
    payload = {
        "api_key": api_key,
        "query": args.query,
        "max_results": args.max_results,
    }

    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 429:
                return WebSearchResult(
                    status="tool_error",
                    error=f"HTTP 429: Rate limit exceeded from Tavily",
                )
            if resp.status_code != 200:
                return WebSearchResult(
                    status="tool_error",
                    error=f"Tavily search error HTTP {resp.status_code}: {resp.text}",
                )

            data = resp.json()
            raw_results = data.get("results", [])
            if not raw_results:
                return WebSearchResult(status="empty", results=[])

            formatted = [
                {
                    "title": r.get("title", ""),
                    "url": r.get("url", ""),
                    "content": r.get("content", ""),
                }
                for r in raw_results[:args.max_results]
            ]
            return WebSearchResult(status="ok", results=formatted)

    except httpx.TimeoutException as e:
        return WebSearchResult(status="timeout", error=f"Tavily search timeout: {str(e)}")
    except Exception as e:
        return WebSearchResult(status="tool_error", error=f"Tavily search error: {str(e)}")
