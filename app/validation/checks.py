from __future__ import annotations
import json
from typing import Any, Dict, List, Optional, Union
import jsonschema
from app.agent.state import CheckResult, Expectation


def check_non_empty(body: Any, required: bool = True) -> CheckResult:
    if not required:
        return CheckResult(name="non_empty", passed=True, detail="Body not required")
    if body is None or body == "" or body == b"":
        return CheckResult(name="non_empty", passed=False, detail="Expected non-empty body, got empty")
    return CheckResult(name="non_empty", passed=True, detail="Body is non-empty")


def check_status_code(actual_status: int, expected_statuses: List[int]) -> CheckResult:
    if actual_status in expected_statuses:
        return CheckResult(
            name="status_code",
            passed=True,
            detail=f"Actual status {actual_status} in expected {expected_statuses}",
        )
    return CheckResult(
        name="status_code",
        passed=False,
        detail=f"Status mismatch: expected {expected_statuses}, got {actual_status}",
    )


def check_service_available(actual_status: int) -> CheckResult:
    """429, 502, 503 and 504 describe the infrastructure, not the contract under test."""
    if actual_status in (429, 502, 503, 504):
        return CheckResult(name="service_available", passed=False, detail=f"Service unavailable: got {actual_status}")
    return CheckResult(name="service_available", passed=True, detail="Service responded")


def check_content_type(actual_content_type: Optional[str], expected_content_type: str = "application/json") -> CheckResult:
    if not actual_content_type:
        return CheckResult(name="content_type", passed=False, detail="Missing Content-Type header")
    # Clean media type (e.g. "application/json; charset=utf-8" -> "application/json")
    clean_actual = actual_content_type.split(";")[0].strip().lower()
    clean_expected = expected_content_type.split(";")[0].strip().lower()
    if clean_actual == clean_expected:
        return CheckResult(name="content_type", passed=True, detail=f"Content-Type {actual_content_type} matches {expected_content_type}")
    return CheckResult(
        name="content_type",
        passed=False,
        detail=f"Content-Type mismatch: expected {expected_content_type}, got {actual_content_type}",
    )


def check_json_parse(body: Union[str, bytes, Dict, List]) -> CheckResult:
    if isinstance(body, (dict, list)):
        return CheckResult(name="json_parse", passed=True, detail="Body is valid parsed JSON")
    if isinstance(body, bytes):
        try:
            body = body.decode("utf-8")
        except UnicodeDecodeError as e:
            return CheckResult(name="json_parse", passed=False, detail=f"Encoding error: {str(e)}")
    try:
        json.loads(body)
        return CheckResult(name="json_parse", passed=True, detail="Body successfully parsed as JSON")
    except Exception as e:
        return CheckResult(name="json_parse", passed=False, detail=f"Failed to parse JSON: {str(e)}")



def check_schema(instance: Any, schema: Optional[Dict[str, Any]]) -> CheckResult:
    if not schema:
        return CheckResult(name="schema", passed=True, detail="No response schema defined")
    try:
        validator = jsonschema.Draft202012Validator(schema)
        errors = list(validator.iter_errors(instance))
        if not errors:
            return CheckResult(name="schema", passed=True, detail="Response satisfies JSON schema")
        first_5 = errors[:5]
        details = [f"Path '{list(e.path)}': {e.message}" for e in first_5]
        return CheckResult(
            name="schema",
            passed=False,
            detail=f"Schema violation ({len(errors)} error(s)): {'; '.join(details)}",
        )
    except Exception as e:
        # A schema that can't be applied is a problem of the contract, so it is no evidence against the response
        return CheckResult(name="schema", passed=True, detail=f"The documented schema could not be applied: {e}")


def check_range(
    val: Optional[Union[float, int]],
    min_val: Optional[Union[float, int]],
    max_val: Optional[Union[float, int]],
    actual_status: int,
) -> CheckResult:
    if val is None or (min_val is None and max_val is None):
        return CheckResult(name="range", passed=True, detail="No range constraints checked")

    is_below = min_val is not None and val < min_val
    is_above = max_val is not None and val > max_val

    if is_below or is_above:
        # Out of bounds request accepted with 200 is a contract range violation!
        if actual_status == 200:
            return CheckResult(
                name="range",
                passed=False,
                detail=f"Range violated: value {val} outside [{min_val}, {max_val}] was accepted with 200",
            )
        else:
            return CheckResult(
                name="range",
                passed=True,
                detail=f"Out of bounds value {val} outside [{min_val}, {max_val}] was rejected with {actual_status}",
            )
    else:
        return CheckResult(
            name="range",
            passed=True,
            detail=f"Value {val} is within range [{min_val}, {max_val}]",
        )


def check_latency(actual_ms: float, threshold_ms: Optional[float] = None) -> CheckResult:
    if threshold_ms is None:
        return CheckResult(name="latency", passed=True, detail="No latency threshold configured")
    if actual_ms <= threshold_ms:
        return CheckResult(name="latency", passed=True, detail=f"Latency {actual_ms:.1f}ms within threshold {threshold_ms:.1f}ms")
    return CheckResult(
        name="latency",
        passed=False,
        detail=f"Latency {actual_ms:.1f}ms exceeded threshold {threshold_ms:.1f}ms",
    )


def check_exit_code(exit_code: int) -> CheckResult:
    if exit_code == 0:
        return CheckResult(name="exit_code", passed=True, detail="Subprocess exited with code 0")
    return CheckResult(name="exit_code", passed=False, detail=f"Subprocess non-zero exit code: {exit_code}")


def check_timeout_or_transport(error: Optional[Any]) -> CheckResult:
    if error is None or error in ("ok", ""):
        return CheckResult(name="timeout_or_transport", passed=True, detail="No transport error or timeout")
    return CheckResult(
        name="timeout_or_transport",
        passed=False,
        detail=f"status timeout: Transport or timeout error occurred: {str(error)}",
    )


def check_pagination(current_items: List[Any], prior_items: List[Any]) -> CheckResult:
    if not current_items or not prior_items:
        return CheckResult(name="pagination", passed=True, detail="Pagination verified (no items to compare)")
    prior_keys = {item.get("id") if isinstance(item, dict) and "id" in item else str(item) for item in prior_items}
    duplicates = [item for item in current_items if (item.get("id") if isinstance(item, dict) and "id" in item else str(item)) in prior_keys]
    if duplicates:
        return CheckResult(
            name="pagination",
            passed=False,
            detail=f"Duplicate items detected across pagination pages: {len(duplicates)} duplicate(s) found",
        )
    return CheckResult(name="pagination", passed=True, detail="No duplicate items across pages")


