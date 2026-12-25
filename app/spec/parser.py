from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import yaml
from pydantic import BaseModel, Field
from app.agent.state import Expectation
from app.spec.contract import resolve_contract


class AuthMethod(BaseModel):
    """How an endpoint takes its credential. header is None if the agent can't send it."""
    header: Optional[str] = "Authorization"
    prefix: str = "Bearer "


class Endpoint(BaseModel):
    path: str
    method: str
    operation_id: Optional[str] = None
    summary: Optional[str] = None
    parameters: List[Dict[str, Any]] = Field(default_factory=list)
    request_body: Optional[Dict[str, Any]] = None
    expectations: Dict[int | str, Expectation] = Field(default_factory=dict)
    security: List[Dict[str, Any]] = Field(default_factory=list)
    auth: AuthMethod = Field(default_factory=AuthMethod)


def _escape_ref_path(path: str) -> str:
    return path.replace("~", "~0").replace("/", "~1")


def _auth_method(security: List[Dict[str, Any]], schemes: Dict[str, Any]) -> AuthMethod:
    unsupported = None
    for requirement in security:
        for name in requirement:
            scheme = schemes.get(name) or {}
            kind, http_scheme = scheme.get("type"), str(scheme.get("scheme", "bearer")).lower()
            if kind == "apiKey" and scheme.get("in") == "header":
                return AuthMethod(header=scheme.get("name") or "X-API-Key", prefix="")
            if kind == "http" and http_scheme == "basic":
                return AuthMethod(prefix="Basic ")
            if kind == "apiKey" or (kind == "http" and http_scheme != "bearer") or kind == "mutualTLS":
                unsupported = AuthMethod(header=None)
                continue
            return AuthMethod()
    return unsupported or AuthMethod()


def parse_openapi(spec_input: Union[str, Dict[str, Any]]) -> List[Endpoint]:
    if isinstance(spec_input, str):
        path = Path(spec_input)
        if path.exists():
            content = path.read_text(encoding="utf-8")
        else:
            content = spec_input

        try:
            raw_data = json.loads(content)
        except Exception:
            raw_data = yaml.safe_load(content)
    else:
        raw_data = spec_input

    resolved_data = resolve_contract(raw_data)

    endpoints: List[Endpoint] = []
    paths: Dict[str, Any] = resolved_data.get("paths", {})
    global_security = resolved_data.get("security") or []
    schemes = resolved_data["components"]["securitySchemes"]

    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue

        common_params = path_item.get("parameters", [])

        for method in ("get", "post", "put", "patch", "delete", "head", "options"):
            op = path_item.get(method)
            if not op or not isinstance(op, dict):
                continue

            op_params = list(common_params) + list(op.get("parameters", []))
            op_security = op.get("security", global_security) or []
            if {} in op_security:  # the credential is optional
                op_security = []

            # Build expectations from documented responses
            expectations: Dict[int | str, Expectation] = {}
            responses: Dict[str, Any] = op.get("responses", {})

            for status_key, resp_obj in responses.items():
                if not isinstance(resp_obj, dict):
                    continue

                status_code: Optional[int] = None
                try:
                    status_code = int(status_key)
                    codes = [status_code]
                except ValueError:
                    codes = [200]
                    if str(status_key).upper() == "2XX":
                        status_code = 200
                        codes = [200, 201, 202, 204]

                schema = None
                content_types = resp_obj.get("content", {})
                if "application/json" in content_types:
                    schema = content_types["application/json"].get("schema")
                elif content_types:
                    first_ct = next(iter(content_types.values()))
                    schema = first_ct.get("schema")

                escaped_path = _escape_ref_path(path)
                source_ref = f"openapi#/paths/{escaped_path}/{method}/responses/{status_key}"

                exp_key = status_code if status_code is not None else status_key
                expectations[exp_key] = Expectation(
                    status_codes=codes,
                    basis="documented",
                    source_ref=source_ref,
                    response_schema=schema,
                )

            # Request body
            req_body = op.get("requestBody")

            endpoint = Endpoint(
                path=path,
                method=method.upper(),
                operation_id=op.get("operationId"),
                summary=op.get("summary"),
                parameters=op_params,
                request_body=req_body,
                expectations=expectations,
                security=op_security,
                auth=_auth_method(op_security, schemes),
            )
            endpoints.append(endpoint)

    return endpoints
