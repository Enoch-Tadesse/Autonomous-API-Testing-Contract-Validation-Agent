import pytest
import httpx
from app.agent.state import CheckResult
from app.validation.checks import (
    check_non_empty,
    check_status_code,
    check_content_type,
    check_json_parse,
    check_schema,
    check_range,
    check_latency,
    check_exit_code,
    check_timeout_or_transport,
)


# Testing every row in testing_guide.md section 3.1:
# All 9 checks must have at least one failing and one passing case.

@pytest.mark.unit
def test_check_non_empty():
    # Failing: 200 with empty body when schema required
    c_fail = check_non_empty(body=None, required=True)
    assert not c_fail.passed
    assert c_fail.name == "non_empty"

    c_fail2 = check_non_empty(body="", required=True)
    assert not c_fail2.passed

    # Passing: non-empty body
    c_pass = check_non_empty(body={"items": []}, required=True)
    assert c_pass.passed


@pytest.mark.unit
def test_check_status_code():
    # Failing: expected [400], actual 200
    c_fail = check_status_code(actual_status=200, expected_statuses=[400])
    assert not c_fail.passed
    assert c_fail.name == "status_code"
    assert "200" in c_fail.detail
    assert "400" in c_fail.detail

    # Passing: actual in expected
    c_pass = check_status_code(actual_status=400, expected_statuses=[400])
    assert c_pass.passed


@pytest.mark.unit
def test_check_content_type():
    # Failing: expected application/json, actual text/html
    c_fail = check_content_type(actual_content_type="text/html", expected_content_type="application/json")
    assert not c_fail.passed
    assert c_fail.name == "content_type"

    # Passing: application/json or application/json; charset=utf-8
    c_pass = check_content_type(actual_content_type="application/json; charset=utf-8", expected_content_type="application/json")
    assert c_pass.passed


@pytest.mark.unit
def test_check_json_parse():
    # Failing: body "{bad"
    c_fail = check_json_parse("{bad")
    assert not c_fail.passed
    assert c_fail.name == "json_parse"

    # Passing: valid json
    c_pass = check_json_parse('{"valid": true}')
    assert c_pass.passed


@pytest.mark.unit
def test_check_schema():
    schema = {
        "type": "object",
        "required": ["distance"],
        "properties": {
            "distance": {"type": "number"}
        }
    }
    # Failing: distance is string, schema says number
    c_fail = check_schema(instance={"distance": "123.45"}, schema=schema)
    assert not c_fail.passed
    assert c_fail.name == "schema"
    assert "distance" in c_fail.detail

    # Passing
    c_pass = check_schema(instance={"distance": 123.45}, schema=schema)
    assert c_pass.passed


@pytest.mark.unit
def test_check_range():
    # Failing: radius=-100 accepted with 200
    c_fail = check_range(val=-100, min_val=1, max_val=50000, actual_status=200)
    assert not c_fail.passed
    assert c_fail.name == "range"

    # Passing: rejected with 400 when out of bounds
    c_pass1 = check_range(val=-100, min_val=1, max_val=50000, actual_status=400)
    assert c_pass1.passed

    # Passing: accepted with 200 when in bounds
    c_pass2 = check_range(val=5000, min_val=1, max_val=50000, actual_status=200)
    assert c_pass2.passed


@pytest.mark.unit
def test_check_latency():
    # Failing: threshold 500 ms, actual 900 ms
    c_fail = check_latency(actual_ms=900, threshold_ms=500)
    assert not c_fail.passed
    assert c_fail.name == "latency"

    # Passing: actual 400 ms <= 500 ms
    c_pass = check_latency(actual_ms=400, threshold_ms=500)
    assert c_pass.passed

    # Passing: no threshold configured
    c_pass_no_thresh = check_latency(actual_ms=900, threshold_ms=None)
    assert c_pass_no_thresh.passed


@pytest.mark.unit
def test_check_exit_code():
    # Failing: subprocess exit 1
    c_fail = check_exit_code(1)
    assert not c_fail.passed
    assert c_fail.name == "exit_code"

    # Passing: exit 0
    c_pass = check_exit_code(0)
    assert c_pass.passed


    # Failing: httpx.ReadTimeout
    c_fail = check_timeout_or_transport(httpx.ReadTimeout("Request timed out"))
    assert not c_fail.passed
    assert c_fail.name == "timeout_or_transport"

    # Passing: no error
    c_pass = check_timeout_or_transport(None)
    assert c_pass.passed


@pytest.mark.unit
def test_checks_edge_cases():
    # non-empty not required
    assert check_non_empty(body=None, required=False).passed

    # content-type None
    assert not check_content_type(actual_content_type=None).passed

    # json_parse with bytes
    assert check_json_parse(b'{"key": "val"}').passed
    assert not check_json_parse(b'\x80abc').passed

    # schema None
    assert check_schema(instance={"any": 1}, schema=None).passed

    # range None
    assert check_range(val=None, min_val=1, max_val=10, actual_status=200).passed

