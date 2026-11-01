import pytest
from app.spec.parser import parse_openapi
from app.tools.generators import generate_parameter_test_cases, generate_endpoint_subtasks


@pytest.fixture
def nearby_endpoint():
    endpoints = parse_openapi("target_api/openapi.yaml")
    return next(e for e in endpoints if e.path == "/v1/restaurants/nearby" and e.method.lower() == "get")


@pytest.mark.unit
def test_generators_radius_exact_set(nearby_endpoint):
    radius_param = next(p for p in nearby_endpoint.parameters if p["name"] == "radius")
    cases = generate_parameter_test_cases(nearby_endpoint, radius_param)

    # Must include exactly: null, wrong_type, 0 (min-1), 1 (min), 50000 (max), 50001 (max+1)
    mutated_values = {}
    for c in cases:
        if c.mutated_field == "radius":
            val = c.query.get("radius")
            mutated_values[c.expectation.source_ref] = val

    # Verify boundary exact values: 0, 1, 50000, 50001
    all_radius_vals = [c.query.get("radius") for c in cases if c.mutated_field == "radius"]
    assert 0 in all_radius_vals, "Must include radius=0 (min - 1)"
    assert 1 in all_radius_vals, "Must include radius=1 (min)"
    assert 50000 in all_radius_vals, "Must include radius=50000 (max)"
    assert 50001 in all_radius_vals, "Must include radius=50001 (max + 1)"
    assert None in all_radius_vals, "Must include null radius"
    assert any(isinstance(v, str) and not v.isdigit() for v in all_radius_vals), "Must include wrong type radius"

    # Crucial assertion from spec: No "missing required" for optional field radius
    missing_radius_cases = [c for c in cases if c.mutated_field == "radius" and "radius" not in c.query]
    assert len(missing_radius_cases) == 0, "Optional parameter radius must never emit 'missing required' mutation"


@pytest.mark.unit
def test_generators_lat_lng_cases(nearby_endpoint):
    lat_param = next(p for p in nearby_endpoint.parameters if p["name"] == "lat")
    lat_cases = generate_parameter_test_cases(nearby_endpoint, lat_param)

    # lat is required -> must have missing required case
    missing_lat_cases = [c for c in lat_cases if c.mutated_field == "lat" and "lat" not in c.query]
    assert len(missing_lat_cases) == 1, "Required parameter lat must emit missing required mutation"

    lat_vals = [c.query.get("lat") for c in lat_cases if c.mutated_field == "lat" and "lat" in c.query]
    assert -91 in lat_vals or -91.0 in lat_vals
    assert -90 in lat_vals or -90.0 in lat_vals
    assert 90 in lat_vals or 90.0 in lat_vals
    assert 91 in lat_vals or 91.0 in lat_vals
    assert None in lat_vals


@pytest.mark.unit
def test_generated_expectations_basis_and_source_ref(nearby_endpoint):
    subtasks = generate_endpoint_subtasks(nearby_endpoint)
    assert len(subtasks) > 5

    for task in subtasks:
        assert task.test_case is not None
        exp = task.test_case.expectation
        assert exp.basis in ("documented", "inferred_source", "inferred_prose")
        assert exp.source_ref, "Every expectation must have a non-empty source_ref"
        assert len(exp.status_codes) > 0


@pytest.mark.unit
def test_generated_auth_and_pagination_subtasks():
    endpoints = parse_openapi("target_api/openapi.yaml")
    favorites_ep = next(e for e in endpoints if e.path == "/v1/favorites" and e.method.lower() == "get")
    fav_tasks = generate_endpoint_subtasks(favorites_ep)
    auth_tasks = [t for t in fav_tasks if t.category == "auth"]
    assert len(auth_tasks) >= 2
    assert any("missing auth" in t.objective for t in auth_tasks)
    assert any("invalid auth" in t.objective for t in auth_tasks)

    nearby_ep = next(e for e in endpoints if e.path == "/v1/restaurants/nearby" and e.method.lower() == "get")
    nearby_tasks = generate_endpoint_subtasks(nearby_ep)
    page_tasks = [t for t in nearby_tasks if t.category == "pagination"]
    assert len(page_tasks) >= 2

