"""Turn an OpenAPI document that somebody uploaded into a plain, self-contained one.

References are replaced by what they point to, but only inside the document: following a link in an uploaded file
would let its author read files on this server or reach its internal network.
"""
from __future__ import annotations
import json
from typing import Any, Collection, Dict, List, Optional, Tuple

import yaml

MAX_NODES = 150_000  # shared and nested references can make a small file enormous
MAX_DEPTH = 80
METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
_LITERAL_KEYS = {"example", "examples", "default", "enum", "const"}
_SCHEMA_KEYS = {"items", "additionalProperties", "not", "contains", "if", "then", "else", "propertyNames",
                "unevaluatedItems", "unevaluatedProperties"}
_SCHEMA_LIST_KEYS = {"allOf", "anyOf", "oneOf", "prefixItems"}
_SCHEMA_MAP_KEYS = {"properties", "patternProperties", "dependentSchemas"}
_DROPPED_SCHEMA_KEYS = {"$ref", "$id", "$schema", "$anchor", "$dynamicRef", "$dynamicAnchor", "$recursiveRef",
                        "$recursiveAnchor", "$defs", "definitions", "discriminator", "xml", "externalDocs"}


class ContractError(ValueError):
    """The document can't be used. The message is written for the person who supplied it."""


class _PlainLoader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    """Reads dates as text, as JSON does."""


_PlainLoader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in _PlainLoader.yaml_implicit_resolvers.items()
}


def read_contract(text: str) -> Dict[str, Any]:
    """Read JSON or YAML and check that it is an OpenAPI 3 document."""
    try:
        data = json.loads(text) if text.lstrip().startswith("{") else yaml.load(text, Loader=_PlainLoader)
    except (ValueError, yaml.YAMLError, RecursionError) as ex:
        mark = getattr(ex, "problem_mark", None)
        line = mark.line + 1 if mark else getattr(ex, "lineno", None)
        where = f" Look at line {line}." if line else ""
        raise ContractError(f"This isn't valid JSON or YAML.{where}") from None
    if isinstance(data, dict) and "swagger" in data:
        raise ContractError("This is a Swagger 2.0 file. Convert it to OpenAPI 3 first, for example at editor.swagger.io.")
    if not isinstance(data, dict) or not str(data.get("openapi", "")).startswith("3."):
        raise ContractError("This isn't an OpenAPI 3 document. It should start with a line like: openapi: 3.0.3")
    if not isinstance(data.get("paths"), dict) or not data["paths"]:
        raise ContractError("This contract doesn't list any paths, so there is nothing to test.")
    return data


class _Resolver:
    def __init__(self, document: Dict[str, Any], drop_patterns: bool):
        self.document = document
        self.drop_patterns = drop_patterns
        self.nodes = 0

    def _count(self) -> None:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise ContractError("This contract is too large to test at once. Remove some endpoints and try again.")

    def follow(self, node: Any, seen: Tuple[str, ...]) -> Tuple[Any, Tuple[str, ...]]:
        """Replace a reference by its target. A reference to something already being expanded becomes {}."""
        while isinstance(node, dict) and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            if not ref.startswith("#"):
                raise ContractError(f"The contract refers to another file ({ref[:80]}). Bundle it into one file first.")
            if ref in seen:
                return {}, seen
            seen = (*seen, ref)
            target: Any = self.document
            for part in ref[1:].strip("/").split("/") if ref != "#" else []:
                part = part.replace("~1", "/").replace("~0", "~")
                if isinstance(target, list) and part.isdigit() and int(part) < len(target):
                    target = target[int(part)]
                elif isinstance(target, dict) and part in target:
                    target = target[part]
                else:
                    raise ContractError(f"The contract refers to something that isn't in it: {ref[:80]}")
            siblings = {key: value for key, value in node.items() if key != "$ref"}
            node = {**target, **siblings} if isinstance(target, dict) else target
        return node, seen

    def literal(self, node: Any, depth: int = 0) -> Any:
        self._count()
        if depth > MAX_DEPTH:
            return None
        if isinstance(node, dict):
            return {str(key): self.literal(value, depth + 1) for key, value in node.items()}
        if isinstance(node, list):
            return [self.literal(value, depth + 1) for value in node]
        return node if isinstance(node, (str, int, float, bool, type(None))) else str(node)

    def schema(self, node: Any, seen: Tuple[str, ...], hidden: str) -> Any:
        """hidden is the flag of properties that this direction doesn't carry: writeOnly or readOnly."""
        self._count()
        node, seen = self.follow(node, seen)
        if not isinstance(node, dict) or len(seen) > MAX_DEPTH:
            return node if isinstance(node, bool) else {}
        result: Dict[str, Any] = {}
        for key, value in node.items():
            if key in _DROPPED_SCHEMA_KEYS or str(key).startswith("x-"):
                continue
            if self.drop_patterns and key in ("pattern", "patternProperties"):
                continue
            if key in _SCHEMA_MAP_KEYS and isinstance(value, dict):
                result[key] = {str(name): self.schema(child, seen, hidden) for name, child in value.items()}
            elif key in _SCHEMA_KEYS:
                result[key] = self.schema(value, seen, hidden)
            elif key in _SCHEMA_LIST_KEYS and isinstance(value, list):
                result[key] = [self.schema(child, seen, hidden) for child in value]
            else:
                result[key] = self.literal(value)
        for bound, exclusive in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
            if isinstance(result.get(exclusive), bool):  # OpenAPI 3.0 style, which JSON Schema doesn't know
                if result.pop(exclusive) and bound in result:
                    result[exclusive] = result.pop(bound)
        if result.pop("nullable", False) and "type" in result:
            types = result["type"] if isinstance(result["type"], list) else [result["type"]]
            result["type"] = [*types, *(["null"] if "null" not in types else [])]
            if isinstance(result.get("enum"), list) and None not in result["enum"]:
                result["enum"] = [*result["enum"], None]
        if isinstance(result.get("required"), list) and isinstance(result.get("properties"), dict):
            unseen = {name for name, child in result["properties"].items() if isinstance(child, dict) and child.get(hidden)}
            result["required"] = [name for name in result["required"] if name not in unseen]
        return result

    def media(self, content: Any, seen: Tuple[str, ...], hidden: str) -> Dict[str, Any]:
        """Keep the JSON body, whatever its exact media type. The agent can't check other formats."""
        for media_type, body in (content or {}).items() if isinstance(content, dict) else ():
            name = str(media_type).split(";")[0].strip().lower()
            body, inner = self.follow(body, seen)
            if (name == "application/json" or name.endswith("+json") or name == "*/*") and isinstance(body, dict):
                kept = {key: self.literal(body[key]) for key in ("example",) if key in body}
                if "schema" in body:
                    kept["schema"] = self.schema(body["schema"], inner, hidden)
                return {"application/json": kept}
        return {}

    def parameter(self, node: Any) -> Optional[Dict[str, Any]]:
        node, seen = self.follow(node, ())
        if not isinstance(node, dict) or not isinstance(node.get("name"), str):
            return None
        result = {key: self.literal(node[key]) for key in ("name", "in", "required", "description", "example") if key in node}
        if "example" not in result and isinstance(node.get("examples"), dict):
            for example in node["examples"].values():
                example, _ = self.follow(example, ())
                if isinstance(example, dict) and "value" in example:
                    result["example"] = self.literal(example["value"])
                    break
        result["schema"] = _simple_type(self.schema(node.get("schema", {}), seen, ""))
        return result

    def operation(self, node: Dict[str, Any], shared: List[Any]) -> Dict[str, Any]:
        result = {key: self.literal(node[key]) for key in ("operationId", "summary", "security") if key in node}
        parameters: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
        for raw in [*shared, *(node.get("parameters") or [])]:
            parameter = self.parameter(raw)
            if parameter:  # an operation's own parameter replaces the shared one
                parameters[parameter["name"], parameter.get("in")] = parameter
        result["parameters"] = list(parameters.values())
        body, seen = self.follow(node.get("requestBody"), ())
        if isinstance(body, dict):
            result["requestBody"] = {"required": bool(body.get("required")),
                                     "content": self.media(body.get("content"), seen, "readOnly")}
        result["responses"] = {}
        for status, raw in (node.get("responses") or {}).items():
            response, seen = self.follow(raw, ())
            if isinstance(response, dict):
                result["responses"][str(status)] = {
                    "description": str(response.get("description", "")),
                    "content": self.media(response.get("content"), seen, "writeOnly"),
                }
        return result


def _simple_type(schema: Any) -> Dict[str, Any]:
    """Reduce a parameter's schema to one type with inclusive bounds, which is what test generation works with."""
    if not isinstance(schema, dict):
        return {}
    for key in ("anyOf", "oneOf", "allOf"):
        options = [_simple_type(option) for option in schema.get(key) or [] if option != {"type": "null"}]
        if len(options) == 1:
            schema = {**options[0], **{name: value for name, value in schema.items() if name != key}}
    types = schema.get("type")
    if isinstance(types, list):
        types = [name for name in types if name != "null"]
        schema = {**schema, "type": types[0] if len(types) == 1 else "string"}
    if "example" not in schema and isinstance(schema.get("examples"), list) and schema["examples"]:
        schema = {**schema, "example": schema["examples"][0]}
    if schema.get("type") == "integer":
        for bound, exclusive, step in (("minimum", "exclusiveMinimum", 1), ("maximum", "exclusiveMaximum", -1)):
            if isinstance(schema.get(exclusive), (int, float)):
                schema = {**schema, bound: int(schema[exclusive]) + step}
    return schema


def resolve_contract(
    document: Dict[str, Any], endpoints: Optional[Collection[str]] = None, drop_patterns: bool = False
) -> Dict[str, Any]:
    """Return a contract without references. With endpoints ("GET /pets"), only those are kept.

    drop_patterns removes regular expressions, because a hostile one can keep the server busy for hours.
    """
    resolver = _Resolver(document, drop_patterns)
    paths: Dict[str, Any] = {}
    for path, raw in (document.get("paths") or {}).items():
        item, _ = resolver.follow(raw, ())
        if not isinstance(item, dict):
            continue
        for method in METHODS:
            wanted = endpoints is None or f"{method.upper()} {path}" in endpoints
            if wanted and isinstance(item.get(method), dict):
                paths.setdefault(str(path), {})[method] = resolver.operation(item[method], item.get("parameters") or [])
    components = document.get("components")
    schemes = components.get("securitySchemes") if isinstance(components, dict) else None
    resolved = {
        name: resolver.literal(resolver.follow(scheme, ())[0]) for name, scheme in (schemes or {}).items()
    }
    result = {"openapi": str(document.get("openapi", "3.0.0")), "paths": paths,
              "components": {"securitySchemes": resolved}}
    if "security" in document:
        result["security"] = resolver.literal(document["security"])
    return result
