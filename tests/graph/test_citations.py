import pytest
from app.agent.state import Claim, Evidence, ToolCallRecord, Finding
from app.report.citations import validate_citations, extract_citations
from app.report.render import render_report_markdown, render_report_json


def test_citation_validation_all_valid():
    tool_calls = [
        ToolCallRecord(call_id="c_001", tool="http_request", args={}, status="ok", duration_ms=12.0)
    ]
    tool_evidence = {
        "ev_001": Evidence(
            id="ev_001",
            call_id="c_001",
            tool="http_request",
            status="ok",
            redacted_request={"url": "http://testserver/v1/res"},
            truncated_response={"status": 200},
        ),
        "ev_doc_001": Evidence(
            id="ev_doc_001",
            source_doc="openapi#/paths/~1v1~1res/get",
            tool="rag_search",
            status="ok",
        ),
    }
    claims = [
        Claim(claim_id="cl_01", text="Endpoint returned 200", evidence_ids=["ev_001"], kind="observation"),
        Claim(claim_id="cl_02", text="Spec defines 200 response", evidence_ids=["ev_doc_001"], kind="observation"),
    ]

    valid_claims, unsupported = validate_citations(claims, tool_evidence, tool_calls)
    assert len(valid_claims) == 2
    assert len(unsupported) == 0


def test_citation_validation_missing_evidence_or_call():
    tool_calls = [
        ToolCallRecord(call_id="c_001", tool="http_request", args={}, status="ok", duration_ms=10.0)
    ]
    tool_evidence = {
        "ev_001": Evidence(
            id="ev_001",
            call_id="c_001",
            tool="http_request",
            status="ok",
        ),
        "ev_orphan": Evidence(
            id="ev_orphan",
            call_id="c_nonexistent",  # Not in tool_calls and no source_doc!
            tool="http_request",
            status="ok",
        )
    }
    claims = [
        # ev_001 is valid
        Claim(claim_id="cl_01", text="Valid claim", evidence_ids=["ev_001"], kind="observation"),
        # ev_missing is completely absent from tool_evidence
        Claim(claim_id="cl_02", text="Missing evidence id", evidence_ids=["ev_missing"], kind="violation"),
        # ev_orphan references non-existent call_id
        Claim(claim_id="cl_03", text="Orphan evidence claim", evidence_ids=["ev_orphan"], kind="violation"),
    ]

    valid_claims, unsupported = validate_citations(claims, tool_evidence, tool_calls)
    assert len(valid_claims) == 1
    assert valid_claims[0].claim_id == "cl_01"
    assert len(unsupported) == 2
    assert {c.claim_id for c in unsupported} == {"cl_02", "cl_03"}


def test_rendered_report_citations_resolve():
    state = {
        "run_id": "run_test_cite",
        "base_url": "http://testserver",
        "status": "complete",
        "tool_calls": [
            ToolCallRecord(call_id="c_001", tool="http_request", args={}, status="ok", duration_ms=10.0)
        ],
        "tool_evidence": {
            "ev_001": Evidence(
                id="ev_001",
                call_id="c_001",
                tool="http_request",
                status="ok",
                redacted_request={"method": "GET", "url": "http://testserver/v1/restaurants/nearby"},
                truncated_response={"status": 500, "body": {"error": "Missing lng"}},
            )
        },
        "findings": {
            "f_001": Finding(
                id="f_001",
                classification="server_error",
                status="confirmed",
                severity="high",
                endpoint="/v1/restaurants/nearby",
                expected="400 Bad Request",
                actual="500 Internal Server Error",
                expectation_basis="documented",
                evidence_ids=["ev_001"],
                repro=["curl -X GET 'http://testserver/v1/restaurants/nearby?lat=37.77'"],
            )
        },
        "claims": [
            Claim(claim_id="cl_001", text="Server error on missing parameter", evidence_ids=["ev_001"], kind="violation")
        ],
        "plan": {},
        "budget": {"steps_used": 5, "tool_calls_used": 1, "replans_used": 0},
    }

    md = render_report_markdown(state)
    assert "[call:c_001]" in md

    # Check extracted citations
    call_ids, doc_ids = extract_citations(md)
    assert "c_001" in call_ids
    for cid in call_ids:
        assert any(tc.call_id == cid for tc in state["tool_calls"])
