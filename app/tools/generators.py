from __future__ import annotations
from typing import Any, Dict, List, Optional
from app.agent.state import Category, Expectation, SubTask, TestCase
from app.spec.parser import Endpoint


def _get_normal_value(schema: Dict[str, Any]) -> Any:
    if "default" in schema:
        return schema["default"]
    p_type = schema.get("type", "string")
    if p_type == "integer":
        min_v = schema.get("minimum", 1)
        max_v = schema.get("maximum", 100)
        return (min_v + max_v) // 2
    elif p_type == "number":
        min_v = schema.get("minimum", 0.0)
        max_v = schema.get("maximum", 100.0)
        return (min_v + max_v) / 2.0
    elif p_type == "boolean":
        return True
    return "sample_value"


def _build_baseline_query(endpoint: Endpoint) -> Dict[str, Any]:
    query: Dict[str, Any] = {}

    for p in endpoint.parameters:
        if p.get("in") != "query":
            continue

        schema = p.get("schema", {})
        name = p["name"]

        if name == "lat":
            query[name] = 37.7749
        elif name == "lng":
            query[name] = -122.4194
        elif name == "radius":
            query[name] = 5000
        elif name == "page":
            query[name] = 1
        elif name == "page_size":
            query[name] = 10
        else:
            query[name] = _get_normal_value(schema)

    return query


def generate_parameter_test_cases(
    endpoint: Endpoint,
    param: Dict[str, Any],
) -> List[TestCase]:
    cases: List[TestCase] = []

    param_name = param["name"]
    location = param.get("in", "query")
    is_required = param.get("required", False)
    schema = param.get("schema", {})
    p_type = schema.get("type", "string")
    min_val = schema.get("minimum")
    max_val = schema.get("maximum")

    # Currently support query and path parameters.
    if location not in ("query", "path"):
        return cases

    # Determine whether rejection status codes are documented.
    exp_400 = endpoint.expectations.get(400)
    exp_422 = endpoint.expectations.get(422)

    documented_errors = []

    if exp_400:
        documented_errors.append(400)

    if exp_422:
        documented_errors.append(422)

    if documented_errors:
        bad_exp = Expectation(
            status_codes=documented_errors,
            basis="documented",
            source_ref=";".join(
                exp.source_ref
                for exp in (exp_400, exp_422)
                if exp
            ),
        )
        assert_bad_status = True
    else:
        bad_exp = Expectation(
            status_codes=[400],
            basis="inferred_prose",
        )
        assert_bad_status = False

    # Expected successful response.
    exp_200 = endpoint.expectations.get(200)

    if exp_200:
        good_exp = Expectation(
            status_codes=[200],
            basis="documented",
            source_ref=exp_200.source_ref,
            response_schema=exp_200.response_schema,
        )
    else:
        good_exp = Expectation(
            status_codes=[200],
            basis="inferred_prose",
            source_ref=f"openapi#/paths/{endpoint.path}/{endpoint.method}/success",
        )

    # Build a test case by mutating the correct parameter location.
    def make_case(
        value: Any,
        expectation: Expectation,
        assert_status: bool,
        remove: bool = False,
    ) -> TestCase:

        path = _build_baseline_path(endpoint)
        query = _build_baseline_query(endpoint)

        if location == "path":
            if not remove:
                path = path.replace(
                    f"{{{param_name}}}",
                    str(value),
                )
        else:
            if remove:
                query.pop(param_name, None)
            else:
                query[param_name] = value

        return TestCase(
            method=endpoint.method,
            path=path,
            query=query,
            mutated_field=param_name,
            expectation=expectation,
            assert_status=assert_status,
            mutated_value=value,
        )

    # 1. Missing required parameter.
    # Path parameters cannot meaningfully be omitted from a URL.
    if is_required and location == "query":
        cases.append(
            make_case(
                value=None,
                expectation=bad_exp,
                assert_status=assert_bad_status,
                remove=True,
            )
        )

    # 2. Null value.
    # Null is meaningful for query parameters, not URL path segments.
    if location == "query":
        cases.append(
            make_case(
                value=None,
                expectation=bad_exp,
                assert_status=assert_bad_status,
            )
        )

    # 3. Wrong type.
    # URL path parameters are strings after URL encoding.
    # Only numeric path parameters can be meaningfully tested this way.
    if location == "query" or p_type in ("integer", "number"):
        wrong_value = (
            "invalid_string_val"
            if p_type in ("integer", "number")
            else 12345
        )

        cases.append(
            make_case(
                value=wrong_value,
                expectation=bad_exp,
                assert_status=assert_bad_status,
            )
        )

    # 4. Boundary values.
    if min_val is not None:
        delta = 1 if p_type == "integer" else 1.0

        # Below minimum.
        cases.append(
            make_case(
                value=min_val - delta,
                expectation=bad_exp,
                assert_status=assert_bad_status,
            )
        )

        # At minimum.
        cases.append(
            make_case(
                value=min_val,
                expectation=good_exp,
                assert_status=True,
            )
        )

    if max_val is not None:
        delta = 1 if p_type == "integer" else 1.0

        # At maximum.
        cases.append(
            make_case(
                value=max_val,
                expectation=good_exp,
                assert_status=True,
            )
        )

        # Above maximum.
        cases.append(
            make_case(
                value=max_val + delta,
                expectation=bad_exp,
                assert_status=assert_bad_status,
            )
        )

    return cases

def _build_baseline_path(endpoint: Endpoint) -> str:
    path = endpoint.path

    for param in endpoint.parameters:
        if param.get("in") != "path":
            continue

        name = param["name"]

        # Preserve the existing seeded restaurant ID.
        if name == "id":
            value = "rest_000"
        else:
            value = _get_normal_value(param.get("schema", {}))

        path = path.replace(f"{{{name}}}", str(value))

    return path

def generate_endpoint_subtasks(endpoint: Endpoint) -> List[SubTask]:
    subtasks: List[SubTask] = []
    task_idx = 1

    # 1. Normal case
    exp_success = endpoint.expectations.get(200) or endpoint.expectations.get(201) or endpoint.expectations.get(204)
    normal_exp = exp_success or Expectation(
        status_codes=[200],
        basis="documented" if exp_success else "inferred_prose",
        source_ref=exp_success.source_ref if exp_success else f"openapi#/paths/{endpoint.path}/{endpoint.method}/normal",
    )
    normal_headers = {}
    if endpoint.security:
        normal_headers = {"Authorization": "Bearer test_token"}
    normal_path = _build_baseline_path(endpoint)

    normal_tc = TestCase(
        method=endpoint.method,
        path=normal_path,
        query=_build_baseline_query(endpoint),
        headers=normal_headers,
        expectation=normal_exp,
    )
    subtasks.append(SubTask(
        id=f"t_{task_idx:03d}",
        endpoint=f"{endpoint.method} {endpoint.path}",
        category="normal",
        objective=f"Verify {endpoint.method} {endpoint.path} normal conforming request",
        priority=1,
        test_case=normal_tc,
    ))
    task_idx += 1

    # 2. Schema check on normal case
    subtasks.append(SubTask(
        id=f"t_{task_idx:03d}",
        endpoint=f"{endpoint.method} {endpoint.path}",
        category="schema",
        objective=f"Validate response schema against contract for {endpoint.method} {endpoint.path}",
        priority=2,
        test_case=normal_tc,
    ))
    task_idx += 1

    # 3. Parameter mutations (boundary and negative)
    for param in endpoint.parameters:
        cases = generate_parameter_test_cases(endpoint, param)
        schema = param.get("schema", {})
        min_val = schema.get("minimum")
        max_val = schema.get("maximum")

        for tc in cases:
            value = tc.mutated_value

            boundary_values = set()
            if min_val is not None:
                delta = 1 if schema.get("type") == "integer" else 1.0
                boundary_values.update({
                    min_val - delta,
                    min_val,
                })

            if max_val is not None:
                delta = 1 if schema.get("type") == "integer" else 1.0
                boundary_values.update({
                    max_val,
                    max_val + delta,
                })

            is_boundary = value in boundary_values

            cat: Category = "boundary" if is_boundary else "negative"

            subtasks.append(SubTask(
                id=f"t_{task_idx:03d}",
                endpoint=f"{endpoint.method} {endpoint.path}",
                category=cat,
                objective=f"Test {param['name']} mutation ({value})",
                priority=3,
                test_case=tc,
            ))
            task_idx += 1

    # 4. Auth checks if security required
    if endpoint.security:
        exp_401 = endpoint.expectations.get(401)
        auth_exp = exp_401 or Expectation(
            status_codes=[401],
            basis="documented" if exp_401 else "inferred_prose",
            source_ref=exp_401.source_ref if exp_401 else f"openapi#/paths/{endpoint.path}/{endpoint.method}/security/401",
        )
        # Missing auth
        tc_no_auth = TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query=_build_baseline_query(endpoint),
            headers={},
            expectation=auth_exp,
        )
        subtasks.append(SubTask(
            id=f"t_{task_idx:03d}",
            endpoint=f"{endpoint.method} {endpoint.path}",
            category="auth",
            objective=f"Verify {endpoint.method} {endpoint.path} rejects request with missing auth",
            priority=2,
            test_case=tc_no_auth,
        ))
        task_idx += 1

        # Invalid auth
        tc_invalid_auth = TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query=_build_baseline_query(endpoint),
            headers={"Authorization": "invalid_token"},
            expectation=auth_exp,
        )
        subtasks.append(SubTask(
            id=f"t_{task_idx:03d}",
            endpoint=f"{endpoint.method} {endpoint.path}",
            category="auth",
            objective=f"Verify {endpoint.method} {endpoint.path} rejects request with invalid auth token",
            priority=2,
            test_case=tc_invalid_auth,
        ))
        task_idx += 1

    # 5. Pagination walk if pagination parameters exist
    param_names = {p["name"] for p in endpoint.parameters}
    if "page" in param_names and "page_size" in param_names:
        page_exp = exp_success or Expectation(
            status_codes=[200],
            basis="documented" if exp_success else "inferred_prose",
            source_ref=exp_success.source_ref if exp_success else f"openapi#/paths/{endpoint.path}/{endpoint.method}/pagination",
        )
        tc_p1 = TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query={**_build_baseline_query(endpoint), "page": 1, "page_size": 2},
            expectation=page_exp,
        )
        subtasks.append(SubTask(
            id=f"t_{task_idx:03d}",
            endpoint=f"{endpoint.method} {endpoint.path}",
            category="pagination",
            objective=f"Verify pagination walk page 1 for {endpoint.method} {endpoint.path}",
            priority=4,
            test_case=tc_p1,
        ))
        task_idx += 1

        tc_p2 = TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query={**_build_baseline_query(endpoint), "page": 2, "page_size": 2},
            expectation=page_exp,
        )
        subtasks.append(SubTask(
            id=f"t_{task_idx:03d}",
            endpoint=f"{endpoint.method} {endpoint.path}",
            category="pagination",
            objective=f"Verify pagination walk page 2 for {endpoint.method} {endpoint.path}",
            priority=4,
            test_case=tc_p2,
        ))
        task_idx += 1

    return subtasks


def generate_subtasks(endpoints: List[Endpoint]) -> List[SubTask]:
    """Generate all subtasks across all provided endpoints."""
    all_subtasks: List[SubTask] = []
    idx = 1
    for ep in endpoints:
        tasks = generate_endpoint_subtasks(ep)
        for t in tasks:
            t.id = f"t_{idx:03d}"
            all_subtasks.append(t)
            idx += 1
    return all_subtasks

