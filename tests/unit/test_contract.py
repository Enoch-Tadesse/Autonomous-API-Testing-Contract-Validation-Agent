"""Uploaded contracts are untrusted and come in many styles."""
import json

import pytest

from app.agent.invocation import curl_command
from app.spec.contract import ContractError, read_contract, resolve_contract
from app.spec.parser import parse_openapi
from app.validation.redact import redact_data

pytestmark = pytest.mark.unit


def contract(schema=None, *, parameters=(), components=None, **extra):
    return {
        "openapi": "3.0.3",
        "paths": {"/things": {"get": {
            "parameters": list(parameters),
            "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": schema or {}}}}},
        }}},
        "components": components or {}, **extra,
    }


def response_schema(document, **options):
    operation = resolve_contract(document, **options)["paths"]["/things"]["get"]
    return operation["responses"]["200"]["content"]["application/json"]["schema"]


@pytest.mark.parametrize("text, message", [
    ("swagger: '2.0'\npaths: {}", "Swagger 2.0"), ("<html>404</html>", "isn't an OpenAPI 3"), ("a: [", "Look at line"),
    ("openapi: 3.0.0\npaths: {}", "doesn't list any paths"), ("", "isn't an OpenAPI 3"),
])
def test_unusable_files_are_explained(text, message):
    with pytest.raises(ContractError, match=message):
        read_contract(text)


def test_yaml_dates_stay_text():
    assert read_contract("openapi: 3.0.0\ninfo: {version: 2025-01-02}\npaths: {/a: {}}")["info"]["version"] == "2025-01-02"


@pytest.mark.parametrize("ref", ["file:///etc/passwd", "http://169.254.169.254/latest", "other.yaml#/A"])
def test_references_outside_the_document_are_never_followed(ref):
    with pytest.raises(ContractError, match="another file"):
        resolve_contract(contract({"$ref": ref}))


def test_recursive_schemas_end():
    node = {"type": "object", "properties": {"child": {"$ref": "#/components/schemas/Node"}}}
    schema = response_schema(contract({"$ref": "#/components/schemas/Node"}, components={"schemas": {"Node": node}}))
    assert schema["properties"]["child"] == {}


def test_a_small_file_cannot_expand_without_limit():
    schemas = {f"S{i}": {"properties": {str(n): {"$ref": f"#/components/schemas/S{i + 1}"} for n in range(10)}} for i in range(9)}
    schemas["S9"] = {"type": "string"}
    with pytest.raises(ContractError, match="too large"):
        resolve_contract(contract({"$ref": "#/components/schemas/S0"}, components={"schemas": schemas}))


def test_openapi_30_keywords_become_json_schema():
    schema = response_schema(contract({
        "type": "object", "required": ["price", "secret"],
        "properties": {
            "price": {"type": "number", "minimum": 0, "exclusiveMinimum": True, "nullable": True},
            "secret": {"type": "string", "writeOnly": True},
        },
    }))
    assert schema["properties"]["price"] == {"type": ["number", "null"], "exclusiveMinimum": 0}
    assert schema["required"] == ["price"], "A response doesn't include write-only properties"


def test_patterns_can_be_dropped():
    document = contract({"type": "string", "pattern": "(a+)+$"})
    assert "pattern" in response_schema(document)
    assert "pattern" not in response_schema(document, drop_patterns=True)


def test_only_the_chosen_endpoints_are_kept():
    document = contract()
    document["paths"]["/other"] = document["paths"]["/things"]
    assert list(resolve_contract(document, ["GET /other"])["paths"]) == ["/other"]


@pytest.mark.parametrize("scheme, header, prefix", [
    ({"type": "http", "scheme": "bearer"}, "Authorization", "Bearer "),
    ({"type": "http", "scheme": "basic"}, "Authorization", "Basic "),
    ({"type": "apiKey", "in": "header", "name": "X-Shop-Key"}, "X-Shop-Key", ""),
    ({"type": "apiKey", "in": "query", "name": "key"}, None, None),
])
def test_the_token_goes_where_the_contract_says(scheme, header, prefix):
    document = contract(components={"securitySchemes": {"main": scheme}}, security=[{"main": []}])
    endpoint = parse_openapi(resolve_contract(document))[0]
    assert endpoint.auth.header == header
    if header:
        assert endpoint.auth.prefix == prefix


def test_keys_in_any_header_are_hidden():
    request = {"method": "GET", "url": "http://shop.example/me", "headers": {"X-Shop-Key": "s3cret", "Accept": "a/b"}}
    hidden = redact_data(request)
    assert "s3cret" not in json.dumps(hidden) and hidden["headers"]["Accept"] == "a/b"
    assert "$API_TOKEN" in curl_command(hidden)
