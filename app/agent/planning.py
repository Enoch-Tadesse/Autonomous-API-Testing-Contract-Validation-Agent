"""Deterministic planning: which tests to run, what to skip, and how to follow up on failures."""
from __future__ import annotations
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.agent.invocation import curl_command
from app.agent.state import Evidence, Finding, SubTask, TestCase
from app.spec.conflicts import ContractConflict
from app.spec.parser import Endpoint
from app.spec.postman import parse_postman_collection
from app.tools.generators import DEFAULT_AUTH_TOKEN, generate_parameter_test_cases

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _case_key(case: TestCase) -> Tuple[Any, ...]:
    query = tuple(sorted((k, str(v)) for k, v in case.query.items()))
    return case.method, case.path, query, "Authorization" in case.headers, str(case.body)


def _match_endpoint(endpoints: List[Endpoint], method: str, path: str) -> Optional[Endpoint]:
    for endpoint in endpoints:
        pattern = re.sub(r"\\\{[^}]+\\\}", r"[^/]+", re.escape(endpoint.path))
        if endpoint.method == method and re.fullmatch(pattern, path):
            return endpoint
    return None


def postman_tasks(
    collection: Any, endpoints: List[Endpoint], existing: Iterable[SubTask], auth_token: Optional[str]
) -> List[SubTask]:
    """Turn saved requests into tasks, dropping any that repeat a generated test."""
    if not collection:
        return []
    seen = {_case_key(t.test_case) for t in existing if t.test_case}
    tasks: List[SubTask] = []
    for case in parse_postman_collection(collection):
        if "Authorization" in case.headers:
            case.headers = {**case.headers, "Authorization": f"Bearer {auth_token or DEFAULT_AUTH_TOKEN}"}
        endpoint = _match_endpoint(endpoints, case.method, case.path)
        if endpoint:
            documented = next((endpoint.expectations[c] for c in (200, 201, 204) if c in endpoint.expectations), None)
            if documented:
                case.expectation = documented
        key = _case_key(case)
        if key in seen:
            continue
        seen.add(key)
        tasks.append(SubTask(
            id=f"pm_{len(tasks) + 1:03d}",
            endpoint=f"{case.method} {endpoint.path if endpoint else case.path}",
            category="normal",
            objective=f"Replay saved Postman request {case.method} {case.path}",
            priority=2,
            test_case=case,
        ))
    return tasks


def skip_untestable(
    tasks: Iterable[SubTask], allow_mutating: bool, auth_token: Optional[str], endpoints: Iterable[Endpoint] = ()
) -> None:
    """Record tests this run cannot perform up front instead of spending budget on them."""
    unsupported = {f"{e.method} {e.path}" for e in endpoints if e.security and not e.auth.header}
    for task in tasks:
        case = task.test_case
        if task.status != "pending" or not case:
            continue
        if case.method.upper() in MUTATING_METHODS and not allow_mutating:
            task.note = "Skipped, because this kind of request changes data."
        elif task.endpoint in unsupported:
            task.note = "Skipped, because the agent can't send this kind of credential."
        elif not auth_token and any(value.endswith(DEFAULT_AUTH_TOKEN) for value in case.headers.values()):
            task.note = "Skipped, because this endpoint needs a valid token."
        else:
            continue
        task.status = "completed"
        task.outcome = "inconclusive"


def _find_parameter(endpoints: List[Endpoint], endpoint: str, name: str) -> Tuple[Optional[Endpoint], Dict[str, Any]]:
    path = endpoint.split()[-1]
    method = endpoint.split()[0] if " " in endpoint else None
    for candidate in endpoints:
        if candidate.path == path and method in (None, candidate.method):
            for param in candidate.parameters:
                if param["name"] == name:
                    return candidate, param
    return None, {}


def disputed_tasks(plan: Dict[str, SubTask], conflict: ContractConflict) -> List[SubTask]:
    """Tests whose expected result depends on which of the two limits is right."""
    low, high = sorted((conflict.spec_value, conflict.other_value))
    result = []
    for task in plan.values():
        case = task.test_case
        if not case or task.endpoint != conflict.endpoint or case.mutated_field != conflict.parameter:
            continue
        value = case.mutated_value
        if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high + 1:
            # The limit itself is valid under both readings
            agreed = low if conflict.field == "maximum" else high
            if value != agreed:
                result.append(task)
    return result


def apply_document_limit(plan: Dict[str, SubTask], conflict: ContractConflict, endpoints: List[Endpoint]) -> None:
    """Retarget the boundary tests of one parameter at the limit a person confirmed."""
    endpoint, param = _find_parameter(endpoints, conflict.endpoint, conflict.parameter)
    if not endpoint:
        return
    updated = {**param, "schema": {**param.get("schema", {}), conflict.field: conflict.other_value}}
    shift = conflict.other_value - conflict.spec_value
    new_cases = {c.mutated_value: c for c in generate_parameter_test_cases(endpoint, updated)
                 if isinstance(c.mutated_value, (int, float))}
    step = 1 if conflict.field == "maximum" else -1
    for task in plan.values():
        case = task.test_case
        if not case or task.endpoint != conflict.endpoint or case.mutated_field != conflict.parameter:
            continue
        if case.mutated_value not in (conflict.spec_value, conflict.spec_value + step):
            continue
        replacement = new_cases.get(case.mutated_value + shift)
        if replacement and task.status in ("pending", "in_progress"):
            replacement.headers = case.headers
            # Confirmed by a person but contradicted by the spec, so not a documented expectation
            replacement.expectation = replacement.expectation.model_copy(
                update={"basis": "inferred_prose", "source_ref": conflict.other_ref}
            )
            task.test_case = replacement
            task.objective = f"Test {conflict.parameter} mutation ({replacement.mutated_value}), limit from the document"


def conflict_finding(conflict: ContractConflict, base_url: str) -> Tuple[Finding, Evidence]:
    """Report a disagreement between two sources, citing both."""
    path = conflict.endpoint.split()[-1]
    evidence = Evidence(
        evidence_id=f"ev_{conflict.id}",
        tool="contract_compare",
        status="ok",
        source_doc=f"{conflict.spec_ref} vs {conflict.other_ref}",
        response={"spec": conflict.spec_value, conflict.kind: conflict.other_value},
    )
    probe = {} if conflict.field == "required" else {
        conflict.parameter: max(conflict.spec_value, conflict.other_value)
        if conflict.field == "maximum" else min(conflict.spec_value, conflict.other_value)
    }
    finding = Finding(
        id=f"finding_{conflict.id}",
        classification="other",
        status="suspected" if conflict.kind == "source" else "inconclusive",
        severity="low",
        endpoint=path,
        parameter=conflict.parameter,
        expected=f"{conflict.parameter} {conflict.field} = {conflict.spec_value} ({conflict.spec_ref})",
        actual=f"{conflict.parameter} {conflict.field} = {conflict.other_value} ({conflict.other_ref})",
        expectation_basis="inferred_source" if conflict.kind == "source" else "inferred_prose",
        evidence_ids=[evidence.evidence_id],
        repro=[curl_command({"method": conflict.endpoint.split()[0], "url": f"{base_url.rstrip('/')}{path}", "query": probe})],
    )
    return finding, evidence


def follow_up_tasks(hypothesis_id: str, origin: Optional[SubTask], endpoints: List[Endpoint]) -> List[SubTask]:
    """Probe around a failed boundary test to see whether the failure is systematic."""
    if not origin or not origin.test_case:
        return []
    case = origin.test_case
    name, value = case.mutated_field, case.mutated_value
    in_query = bool(name) and name in case.query
    if not in_query or not isinstance(value, (int, float)) or isinstance(value, bool):
        values: List[Any] = [value]  # nothing to vary, so check that the failure repeats
    else:
        _, param = _find_parameter(endpoints, origin.endpoint, name)
        schema = param.get("schema", {})
        low, high = schema.get("minimum"), schema.get("maximum")
        below = low is not None and value < low
        above = high is not None and value > high
        if below:
            values = [low - 1, low - 2] + ([high + 1] if high is not None else [])
        elif above:
            values = [high + 1, high + 2] + ([low - 1] if low is not None else [])
        elif low is not None and value == low:
            values = [low, low + 1]
        elif high is not None and value == high:
            values = [high, high - 1]
        else:
            values = [value, value - 1, value + 1]
    tasks = []
    for item in values:
        query = {**case.query, name: item} if in_query else dict(case.query)
        tasks.append(SubTask(
            id=f"followup_{hypothesis_id}_{item}",
            endpoint=origin.endpoint,
            category="boundary",
            objective=f"Follow-up for hypothesis {hypothesis_id}: {name or 'same request'}={item}",
            parent_id=hypothesis_id,
            test_case=case.model_copy(update={"query": query, "mutated_value": item}),
        ))
    return tasks
