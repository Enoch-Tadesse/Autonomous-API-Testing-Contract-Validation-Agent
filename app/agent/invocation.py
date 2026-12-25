from __future__ import annotations
import json
import re
import shlex
from typing import Any, Dict
from urllib.parse import urlencode

from app.agent.state import SubTask


def build_tool_args(task: SubTask, base_url: str) -> Dict[str, Any]:
    """Build the deterministic arguments for a task, or {} when an LLM must choose them."""
    if task.tool_args:
        return dict(task.tool_args)
    case = task.test_case
    if not case:
        return {}
    base = (base_url or "").rstrip("/")
    path = case.path or case.endpoint or ""
    return {
        "method": case.method,
        "url": f"{base}{path}" if path.startswith("/") else f"{base}/{path}",
        "query": case.query,
        "headers": case.headers,
        "body": case.body,
    }


def curl_command(request: Dict[str, Any]) -> str:
    """Render a stored (already redacted) request as a command someone can run."""
    query = request.get("query") or {}
    url = str(request.get("url", ""))
    if query:
        # Null parameters are sent as empty strings, so show them the same way
        pairs = {key: "" if value is None else value for key, value in query.items()}
        url += ("&" if "?" in url else "?") + urlencode(pairs, doseq=True)
    parts = ["curl", "-X", str(request.get("method", "GET")).upper(), shlex.quote(url)]
    for name, value in (request.get("headers") or {}).items():
        if "REDACTED" in str(value):
            prefix = "Bearer " if name.lower() == "authorization" else ""
            parts += ["-H", f'"{re.sub(r"[^A-Za-z0-9_-]", "", name)}: {prefix}$API_TOKEN"']
        else:
            parts += ["-H", shlex.quote(f"{name}: {value}")]
    if request.get("body") is not None:
        parts += ["-H", "'Content-Type: application/json'", "-d", shlex.quote(json.dumps(request["body"]))]
    return " ".join(parts)
