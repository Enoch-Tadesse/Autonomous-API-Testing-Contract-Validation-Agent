from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import yaml
import jsonref
from pydantic import BaseModel, Field
from app.agent.state import Expectation


class Endpoint(BaseModel):
    path: str
    method: str
    operation_id: Optional[str] = None
    summary: Optional[str] = None
    parameters: List[Dict[str, Any]] = Field(default_factory=list)
    request_body: Optional[Dict[str, Any]] = None
    expectations: Dict[int | str, Expectation] = Field(default_factory=dict)
    security: List[Dict[str, Any]] = Field(default_factory=list)


def _escape_ref_path(path: str) -> str:
    return path.replace("~", "~0").replace("/", "~1")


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

    # Resolve $ref pointers
    resolved_data = jsonref.replace_refs(raw_data, proxies=False)

    endpoints: List[Endpoint] = []
    paths: Dict[str, Any] = resolved_data.get("paths", {})
    global_security = resolved_data.get("security", [])

    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue

        common_params = path_item.get("parameters", [])

        for method in ("get", "post", "put", "patch", "delete", "head", "options"):
            op = path_item.get(method)
            if not op or not isinstance(op, dict):
                continue

            op_params = list(common_params) + list(op.get("parameters", []))
            op_security = op.get("security", global_security)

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
            )
            endpoints.append(endpoint)

    return endpoints
