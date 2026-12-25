from __future__ import annotations
import asyncio
from contextvars import ContextVar
from typing import Any, Dict, Optional
from urllib.parse import urlparse
import httpx
from pydantic import BaseModel, Field
from app.validation.redact import redact_data


class HttpRequestArgs(BaseModel):
    method: str
    url: str
    query: Dict[str, Any] = Field(default_factory=dict)
    headers: Dict[str, str] = Field(default_factory=dict)
    body: Optional[Any] = None


class ToolResult(BaseModel):
    status: str  # ok, arg_error, timeout, tool_error, empty, nonzero_exit, blocked
    request: Dict[str, Any] = Field(default_factory=dict)
    response: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None


_test_client: Optional[httpx.AsyncClient] = None

# Set for a run whose target lives in this process, so that its requests never touch the network
run_transport: ContextVar[Optional[httpx.AsyncBaseTransport]] = ContextVar("run_transport", default=None)


class HttpGateState:

    def __init__(self, base_url: str = "http://localhost:9000", allow_mutating: bool = False, max_calls_per_endpoint: int = 25):
        self.base_url = base_url.rstrip("/")
        self.allow_mutating = allow_mutating
        self.max_calls_per_endpoint = max_calls_per_endpoint
        self.call_counts: Dict[str, int] = {}
        self.lock = asyncio.Lock()


def _is_url_allowed(url: str, base_url: str) -> bool:
    try:
        target_parsed = urlparse(url)
        base_parsed = urlparse(base_url)
        # Compare netloc (hostname + port) and scheme
        return target_parsed.netloc.lower() == base_parsed.netloc.lower() and target_parsed.scheme.lower() == base_parsed.scheme.lower()
    except Exception:
        return False


def _truncate_body(body: Any, max_bytes: int = 8192, max_json_bytes: int = 262_144) -> Any:
    if isinstance(body, str):
        if len(body) > max_bytes:
            return body[:max_bytes] + "... [TRUNCATED]"
        return body
    elif isinstance(body, (dict, list)):
        import json
        dumped = json.dumps(body)
        # JSON keeps a higher limit because a cut-off document cannot be checked against its schema.
        if len(dumped) > max_json_bytes:
            return dumped[:max_bytes] + "... [TRUNCATED]"
        return body
    return body


async def execute_http_request(
    args: HttpRequestArgs,
    gate: Optional[HttpGateState] = None,
    timeout_s: float = 10.0,
) -> ToolResult:
    gate = gate or HttpGateState()
    method = args.method.upper()

    # 1. Base URL allowlist check
    if not _is_url_allowed(args.url, gate.base_url):
        return ToolResult(
            status="blocked",
            error=f"URL outside base allowlist: {args.url} does not match {gate.base_url}",
        )

    # 2. Mutating method safety gate
    if method in ("POST", "PUT", "PATCH", "DELETE"):
        if not gate.allow_mutating:
            return ToolResult(
                status="blocked",
                error=f"Mutating method {method} blocked: allow_mutating is False",
            )

    # 3. Endpoint call count cap (max 25 per endpoint)
    parsed = urlparse(args.url)
    endpoint_key = f"{method} {parsed.path}"
    current_calls = gate.call_counts.get(endpoint_key, 0)
    if current_calls >= gate.max_calls_per_endpoint:
        return ToolResult(
            status="blocked",
            error=f"Endpoint call limit exceeded (max {gate.max_calls_per_endpoint} calls to {endpoint_key})",
        )

    # Concurrency 1 lock
    async with gate.lock:
        gate.call_counts[endpoint_key] = current_calls + 1

        stored_request = redact_data({
            "method": method,
            "url": args.url,
            "query": args.query,
            "headers": args.headers,
            "body": args.body,
        })

        try:
            query_params = args.query if args.query else None
            if _test_client is not None:
                resp = await _test_client.request(
                    method=method,
                    url=args.url,
                    params=query_params,
                    headers=args.headers,
                    json=args.body if isinstance(args.body, (dict, list)) else None,
                    content=args.body if isinstance(args.body, (str, bytes)) else None,
                    timeout=timeout_s,
                )
            else:
                async with httpx.AsyncClient(timeout=timeout_s, transport=run_transport.get()) as client:
                    resp = await client.request(
                        method=method,
                        url=args.url,
                        params=query_params,
                        headers=args.headers,
                        json=args.body if isinstance(args.body, (dict, list)) else None,
                        content=args.body if isinstance(args.body, (str, bytes)) else None,
                    )

            # Parse body
            try:
                body = resp.json()
            except Exception:
                body = resp.text

            truncated_body = _truncate_body(body)

            stored_response = {
                "status": resp.status_code,
                "headers": dict(resp.headers),
                "body": truncated_body,
                "truncated": truncated_body is not body,
            }

            return ToolResult(
                status="ok",
                request=stored_request,
                response=stored_response,
            )


        except httpx.TimeoutException as e:
            return ToolResult(
                status="timeout",
                request=stored_request,
                error=f"HTTP request timeout: {str(e)}",
            )
        except Exception as e:
            return ToolResult(
                status="tool_error",
                request=stored_request,
                error=f"HTTP request error: {str(e)}",
            )
