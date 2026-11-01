import pytest
from pathlib import Path
from app.spec.parser import parse_openapi, Endpoint


@pytest.fixture
def spec_path():
    path = Path("target_api/openapi.yaml")
    assert path.exists()
    return str(path)


@pytest.mark.unit
def test_parse_openapi_endpoints(spec_path):
    endpoints = parse_openapi(spec_path)
    assert len(endpoints) >= 3

    paths = {(e.method.upper(), e.path) for e in endpoints}
    assert ("GET", "/v1/restaurants/nearby") in paths
    assert ("GET", "/v1/restaurants/{id}") in paths
    assert ("GET", "/v1/favorites") in paths
    assert ("POST", "/v1/favorites") in paths
    assert ("DELETE", "/v1/favorites/{id}") in paths


@pytest.mark.unit
def test_parse_openapi_parameters_and_constraints(spec_path):
    endpoints = parse_openapi(spec_path)
    nearby_ep = next(e for e in endpoints if e.path == "/v1/restaurants/nearby" and e.method.lower() == "get")

    params = {p["name"]: p for p in nearby_ep.parameters}
    assert "lat" in params
    assert "lng" in params
    assert "radius" in params

    assert params["lat"]["required"] is True
    assert params["lng"]["required"] is True
    assert params["radius"]["required"] is False

    assert params["lat"]["schema"]["minimum"] == -90
    assert params["lat"]["schema"]["maximum"] == 90
    assert params["radius"]["schema"]["minimum"] == 1
    assert params["radius"]["schema"]["maximum"] == 50000


@pytest.mark.unit
def test_parse_openapi_expectations_basis_tagging(spec_path):
    endpoints = parse_openapi(spec_path)
    nearby_ep = next(e for e in endpoints if e.path == "/v1/restaurants/nearby" and e.method.lower() == "get")

    assert len(nearby_ep.expectations) >= 2
    for code, exp in nearby_ep.expectations.items():
        assert exp.basis == "documented"
        assert exp.source_ref.startswith("openapi#")
        assert str(code) in exp.source_ref
        assert len(exp.status_codes) > 0


@pytest.mark.unit
def test_ref_resolution():
    endpoints = parse_openapi("target_api/openapi.yaml")
    nearby_ep = next(e for e in endpoints if e.path == "/v1/restaurants/nearby" and e.method.lower() == "get")
    exp_200 = nearby_ep.expectations[200]
    assert exp_200.response_schema is not None
    # Verify $ref was resolved: schema properties should contain items
    assert "items" in exp_200.response_schema.get("properties", {})


@pytest.mark.unit
def test_parse_from_dict_and_string():
    minimal_spec = {
        "openapi": "3.0.0",
        "info": {"title": "Test", "version": "1.0"},
        "paths": {
            "/ping": {
                "get": {
                    "responses": {
                        "200": {"description": "pong"}
                    }
                }
            }
        }
    }
    # From dict
    eps1 = parse_openapi(minimal_spec)
    assert len(eps1) == 1
    assert eps1[0].path == "/ping"

    # From string
    import yaml
    yaml_str = yaml.dump(minimal_spec)
    eps2 = parse_openapi(yaml_str)
    assert len(eps2) == 1
    assert eps2[0].path == "/ping"

