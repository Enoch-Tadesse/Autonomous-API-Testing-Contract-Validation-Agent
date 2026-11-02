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
        if p.get("in") == "query":
            schema = p.get("schema", {})
            name = p["name"]
            # Set baseline for parameters
            if name == "lat":
                query["lat"] = 37.7749
            elif name == "lng":
                query["lng"] = -122.4194
            elif name == "radius":
                query["radius"] = 5000
            elif name == "page":
                query["page"] = 1
            elif name == "page_size":
                query["page_size"] = 10
            else:
                query[name] = _get_normal_value(schema)
    return query


def generate_parameter_test_cases(endpoint: Endpoint, param: Dict[str, Any]) -> List[TestCase]:
    cases: List[TestCase] = []
    param_name = param["name"]
    is_required = param.get("required", False)
    schema = param.get("schema", {})
    p_type = schema.get("type", "string")
    min_val = schema.get("minimum")
    max_val = schema.get("maximum")

    # Documented 400 expectation
    exp_400 = endpoint.expectations.get(400)
    if exp_400:
        bad_exp = Expectation(
            status_codes=[400],
            basis="documented",
            source_ref=exp_400.source_ref,
            response_schema=exp_400.response_schema,
        )
    else:
        bad_exp = Expectation(
            status_codes=[400],
            basis="inferred_prose",
            source_ref=f"openapi#/paths/{endpoint.path}/{endpoint.method}/parameters/{param_name}/rejection",
        )

    # Documented 200 expectation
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

    # 1. Missing required (ONLY if required)
    if is_required:
        q = _build_baseline_query(endpoint)
        q.pop(param_name, None)
        cases.append(TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query=q,
            mutated_field=param_name,
            expectation=bad_exp,
        ))

    # 2. Null value
    q_null = _build_baseline_query(endpoint)
    q_null[param_name] = None
    cases.append(TestCase(
        method=endpoint.method,
        path=endpoint.path,
        query=q_null,
        mutated_field=param_name,
        expectation=bad_exp,
    ))

    # 3. Wrong type
    q_wrong = _build_baseline_query(endpoint)
    if p_type in ("integer", "number"):
        q_wrong[param_name] = "invalid_string_val"
    else:
        q_wrong[param_name] = 12345
    cases.append(TestCase(
        method=endpoint.method,
        path=endpoint.path,
        query=q_wrong,
        mutated_field=param_name,
        expectation=bad_exp,
    ))

    # 4. Boundary values (min-1, min, max, max+1)
    if min_val is not None:
        delta = 1 if p_type == "integer" else 1.0
        # below minimum (min - delta) -> expected rejection (400)
        q_below = _build_baseline_query(endpoint)
        q_below[param_name] = min_val - delta
        cases.append(TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query=q_below,
            mutated_field=param_name,
            expectation=bad_exp,
        ))

        # at minimum (min) -> expected 200
        q_at_min = _build_baseline_query(endpoint)
        q_at_min[param_name] = min_val
        cases.append(TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query=q_at_min,
            mutated_field=param_name,
            expectation=good_exp,
        ))

    if max_val is not None:
        delta = 1 if p_type == "integer" else 1.0
        # at maximum (max) -> expected 200
        q_at_max = _build_baseline_query(endpoint)
        q_at_max[param_name] = max_val
        cases.append(TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query=q_at_max,
            mutated_field=param_name,
            expectation=good_exp,
        ))

        # above maximum (max + delta) -> expected rejection (400)
        q_above = _build_baseline_query(endpoint)
        q_above[param_name] = max_val + delta
        cases.append(TestCase(
            method=endpoint.method,
            path=endpoint.path,
            query=q_above,
            mutated_field=param_name,
            expectation=bad_exp,
        ))

    return cases


def generate_endpoint_subtasks(endpoint: Endpoint) -> List[SubTask]:
    subtasks: List[SubTask] = []
    task_idx = 1

    # 1. Normal case
    exp_200 = endpoint.expectations.get(200)
    normal_exp = exp_200 or Expectation(
        status_codes=[200],
        basis="documented" if exp_200 else "inferred_prose",
        source_ref=exp_200.source_ref if exp_200 else f"openapi#/paths/{endpoint.path}/{endpoint.method}/normal",
    )
    normal_headers = {}
    if endpoint.security:
        normal_headers = {"Authorization": "Bearer test_token"}
    normal_path = endpoint.path
    if "{id}" in normal_path:
        normal_path = normal_path.replace("{id}", "rest_000")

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
        for tc in cases:
            # Determine category: boundary if mutated to min/max/min-1/max+1, else negative
            is_boundary = tc.expectation.status_codes == [200] or (
                param.get("schema", {}).get("minimum") is not None
                and tc.query.get(param["name"]) in (
                    param["schema"]["minimum"] - 1,
                    param["schema"]["minimum"],
                    param.get("schema", {}).get("maximum"),
                    (param.get("schema", {}).get("maximum") or 0) + 1,
                )
            )
            cat: Category = "boundary" if is_boundary else "negative"

            subtasks.append(SubTask(
                id=f"t_{task_idx:03d}",
                endpoint=f"{endpoint.method} {endpoint.path}",
                category=cat,
                objective=f"Test {param['name']} mutation ({tc.query.get(param['name'])})",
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
            headers={"Authorization": "Bearer invalid_secret_token"},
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
        page_exp = exp_200 or Expectation(
            status_codes=[200],
            basis="documented" if exp_200 else "inferred_prose",
            source_ref=exp_200.source_ref if exp_200 else f"openapi#/paths/{endpoint.path}/{endpoint.method}/pagination",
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

