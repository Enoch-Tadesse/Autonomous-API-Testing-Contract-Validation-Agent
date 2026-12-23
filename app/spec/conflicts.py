"""Find places where a prose document or the source code disagrees with the OpenAPI spec."""
from __future__ import annotations
import ast
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple
from pydantic import BaseModel

from app.spec.parser import Endpoint

_NUMBER = r"(-?\d[\d,]*(?:\.\d+)?)"
_LIMIT_WORDS = {
    "maximum": r"(?:maximum|max|at most|up to|no more than|must not exceed|cannot exceed)",
    "minimum": r"(?:minimum|min|at least|no less than)",
}
_HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


class ContractConflict(BaseModel):
    id: str
    kind: Literal["document", "source"]
    endpoint: str
    parameter: str
    field: Literal["minimum", "maximum", "required"]
    spec_value: Any
    other_value: Any
    spec_ref: str
    other_ref: str
    resolution: Literal["open", "spec", "document", "unresolved"] = "open"

    @property
    def question(self) -> str:
        return (
            f"The OpenAPI spec says the {self.field} of '{self.parameter}' on {self.endpoint} is "
            f"{self.spec_value}, but the supplied document says {self.other_value}. Which is correct?"
        )

    @property
    def options(self) -> List[str]:
        return [f"{self.spec_value} (spec)", f"{self.other_value} (document)"]

    def resolve(self, answer: Any) -> None:
        """Apply a person's answer. The spec wins unless the answer clearly picks the document."""
        text = str(answer).lower()
        numbers = {_to_number(n) for n in re.findall(_NUMBER, text)}
        picks_document = self.other_value in numbers or "document" in text
        picks_spec = self.spec_value in numbers or "spec" in text
        self.resolution = "document" if picks_document and not picks_spec else "spec"


def _to_number(raw: str) -> float | int:
    value = float(raw.replace(",", ""))
    return int(value) if value.is_integer() else value


def _spec_ref(endpoint: Endpoint, parameter: str) -> str:
    escaped = endpoint.path.replace("~", "~0").replace("/", "~1")
    return f"openapi#/paths/{escaped}/{endpoint.method.lower()}/parameters/{parameter}"


def _documented_limit(text: str, parameter: str, field: str) -> Optional[Tuple[float | int, str]]:
    name = re.escape(parameter).replace("_", "[_ ]")
    words = _LIMIT_WORDS[field]
    patterns = (
        rf"\b{name}\b[^.;\n\d]*?\b{words}\b[^.;\n\d-]*{_NUMBER}",
        rf"\b{words}\s+{name}\b[^.;\n\d-]*{_NUMBER}",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _to_number(match.group(1)), match.group(0).strip()
    return None


def find_document_conflicts(endpoints: List[Endpoint], text: Optional[str]) -> List[ContractConflict]:
    conflicts: List[ContractConflict] = []
    if not text:
        return conflicts
    for endpoint in endpoints:
        for param in endpoint.parameters:
            schema = param.get("schema", {})
            for field in ("minimum", "maximum"):
                spec_value = schema.get(field)
                found = _documented_limit(text, param["name"], field)
                if spec_value is None or not found or found[0] == spec_value:
                    continue
                conflicts.append(ContractConflict(
                    id=f"conflict_{len(conflicts) + 1:03d}",
                    kind="document",
                    endpoint=f"{endpoint.method} {endpoint.path}",
                    parameter=param["name"],
                    field=field,
                    spec_value=spec_value,
                    other_value=found[0],
                    spec_ref=_spec_ref(endpoint, param["name"]),
                    other_ref=f'document: "{found[1]}"',
                ))
    return conflicts


def _is_required(default: Optional[ast.expr]) -> bool:
    if default is None:
        return True
    if isinstance(default, ast.Call):  # Query(...), Query(None), Query(default=5)
        value = default.args[0] if default.args else None
        for keyword in default.keywords:
            if keyword.arg == "default":
                value = keyword.value
        return value is None or (isinstance(value, ast.Constant) and value.value is Ellipsis)
    return False


def scan_python_parameters(source_path: str) -> Dict[Tuple[str, str], Dict[str, Tuple[bool, str]]]:
    """Map (METHOD, path) to {parameter: (required, source reference)} for FastAPI-style routes."""
    root = Path(source_path)
    files = [root] if root.is_file() else sorted(root.rglob("*.py")) if root.is_dir() else []
    routes: Dict[Tuple[str, str], Dict[str, Tuple[bool, str]]] = {}
    for file in files:
        if file.suffix != ".py":
            continue
        try:
            tree = ast.parse(file.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr in _HTTP_METHODS
                    and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                ):
                    continue
                args = node.args.args
                padding: List[Optional[ast.expr]] = [None] * (len(args) - len(node.args.defaults))
                routes[(decorator.func.attr.upper(), str(decorator.args[0].value))] = {
                    arg.arg: (_is_required(default), f"source#{file.name}:{arg.lineno}")
                    for arg, default in zip(args, padding + list(node.args.defaults))
                }
    return routes


def find_source_conflicts(endpoints: List[Endpoint], source_path: Optional[str]) -> List[ContractConflict]:
    conflicts: List[ContractConflict] = []
    if not source_path:
        return conflicts
    routes = scan_python_parameters(source_path)
    for endpoint in endpoints:
        source_params = routes.get((endpoint.method, endpoint.path), {})
        for param in endpoint.parameters:
            if param.get("in") != "query" or param["name"] not in source_params:
                continue
            source_required, ref = source_params[param["name"]]
            spec_required = bool(param.get("required", False))
            if source_required == spec_required:
                continue
            conflicts.append(ContractConflict(
                id=f"source_conflict_{len(conflicts) + 1:03d}",
                kind="source",
                endpoint=f"{endpoint.method} {endpoint.path}",
                parameter=param["name"],
                field="required",
                spec_value=spec_required,
                other_value=source_required,
                spec_ref=_spec_ref(endpoint, param["name"]),
                other_ref=ref,
            ))
    return conflicts
