"""Findings must be understandable without knowing the agent's internal terms."""
import pytest

from app.agent.state import Evidence, Finding, SubTask
from app.report.builder import RecommendationItem, ReportNarrative
from app.report.render import render_report_markdown
from app.report.wording import explain

pytestmark = pytest.mark.unit


def finding(classification, expected, actual, **extra):
    return Finding(**{
        "id": "f1", "classification": classification, "status": "confirmed", "severity": "medium", "endpoint": "/products",
        "expected": expected, "actual": actual, "expectation_basis": "documented", "evidence_ids": ["ev_1"], "repro": [], **extra,
    })


def schema(*errors):
    details = "; ".join(f"Path '{path}': {message}" for path, message in errors)
    return finding("schema_mismatch", "Response conforming to contract JSON schema", f"Schema violation ({len(errors)} error(s)): {details}")


@pytest.mark.parametrize("found, title, actual", [
    (schema((["items", 0, "price"], "'9.5' is not of type 'number'"), (["items", 1, "price"], "'19' is not of type 'number'")),
     "Sends price in the wrong format", "price was the text '9.5'."),
    (schema((["items", 0, "price"], "'9' is not of type 'number'"), (["items", 0, "id"], "'1' is not of type 'integer'")),
     "Sends price in the wrong format", "price was the text '9'. Other fields were wrong too: id."),
    (schema(([], "'id' is a required property")), "Leaves out id", "id was missing."),
    (schema(([], "[] is not of type 'object'")), "Answers in the wrong format", "The answer was []."),
    (schema((["size"], "0 is less than the minimum of 1")),
     "Sends a value for size that the contract doesn't allow", "size: 0 is less than the minimum of 1"),
    (finding("contract_violation", "Status in [400, 422]", "Status 200 (sent limit=0)"),
     "Accepts limit=0, which the contract forbids", "limit=0 was accepted with status 200."),
    (finding("contract_violation", "Status in [400]", "Status 200 (sent no q)"),
     "Accepts a request without q, which the contract forbids", "A request without q was accepted with status 200."),
    (finding("contract_violation", "Status in [200]", "Status 400 (sent limit=50)"),
     "Refuses limit=50, which the contract allows", "limit=50 was refused with status 400."),
    (finding("contract_violation", "Status in [200]", "Status 302"), "Answers the request with the wrong status", "It answered with status 302."),
    (finding("server_error", "Status in [400]", "Status 500 (sent no q)"), "Crashes when q is missing", "It failed with status 500."),
    (finding("auth_defect", "Status in [401]", "Status 200"), "Lets people in without a valid token", "It answered normally with status 200."),
    (finding("other", "Something", "Something else"), "Disagrees with the contract", "Something else"),
])
def test_findings_are_explained(found, title, actual):
    explanation = explain(found)
    assert (explanation.title, explanation.actual) == (title, actual)


def test_report_puts_problems_first_and_keeps_the_proof():
    skipped = dict(endpoint="DELETE /products", category="normal", status="completed", outcome="inconclusive", note="Skipped: changes data")
    state = {
        "run_id": "run_1", "status": "complete", "base_url": "http://shop.example",
        "findings": {"f1": finding("contract_violation", "Status in [400]", "Status 200 (sent limit=0)", repro=["curl http://shop.example"])},
        "tool_evidence": {"ev_1": Evidence(evidence_id="ev_1", call_id="c_1")},
        "plan": {
            "t1": SubTask(id="t1", endpoint="GET /products", category="normal", status="completed", outcome="pass"),
            "t2": SubTask(id="t2", endpoint="GET /products", category="boundary", status="completed", outcome="fail"),
            "t3": SubTask(id="t3", **skipped), "t4": SubTask(id="t4", **skipped),
        },
        "narrative": ReportNarrative(summary="Listing works.", recommendations=[RecommendationItem(title="Check limit", description="Refuse 0.")]),
    }
    report = render_report_markdown(state)
    sections = [line[3:] for line in report.splitlines() if line.startswith("## ")]
    assert sections == ["Summary", "Confirmed problems", "How to fix them", "Tests without a verdict", "Coverage", "Run details", "Evidence"]
    assert "**1 confirmed problem** in `http://shop.example`. 1 of 2 tests passed." in report
    assert "- `DELETE /products` 2 tests. Skipped: changes data" in report
    assert "| `GET /products` | 2 | 1 | 1 | 0 | 0 |" in report
    assert "[call:c_1]" in report.split("## Evidence")[1]
