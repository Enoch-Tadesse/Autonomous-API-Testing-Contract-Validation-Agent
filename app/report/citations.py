import re
from typing import List, Tuple, Dict, Any, Optional
from app.agent.state import Claim, Evidence, ToolCallRecord


CALL_CITATION_REGEX = re.compile(r"\[call:([A-Za-z0-9_-]+)\]")
DOC_CITATION_REGEX = re.compile(r"\[doc:([^\]]+)\]")


def extract_citations(text: str) -> Tuple[List[str], List[str]]:
    """Extract all [call:id] and [doc:id] citation tokens from text."""
    call_ids = CALL_CITATION_REGEX.findall(text)
    doc_ids = DOC_CITATION_REGEX.findall(text)
    return call_ids, doc_ids


def validate_citations(
    claims: List[Claim],
    tool_evidence: Dict[str, Evidence],
    tool_calls: List[ToolCallRecord],
) -> Tuple[List[Claim], List[Claim]]:
    """Validate claims against tool_evidence and tool_calls.

    Every claim must carry at least one evidence id that exists in tool_evidence,
    and every referenced evidence record must link to a call_id present in tool_calls
    or have a valid source_doc.
    
    Returns:
        (valid_claims, unsupported_claims)
    """
    valid_call_ids = {tc.call_id for tc in tool_calls if tc.call_id}
    valid_claims: List[Claim] = []
    unsupported_claims: List[Claim] = []

    for claim in claims:
        if not claim.evidence_ids:
            unsupported_claims.append(claim)
            continue

        is_claim_valid = True
        for eid in claim.evidence_ids:
            evidence = tool_evidence.get(eid)
            if not evidence:
                is_claim_valid = False
                break

            # Must have either source_doc or valid call_id in tool_calls
            has_source_doc = bool(evidence.source_doc)
            has_valid_call = bool(evidence.call_id and evidence.call_id in valid_call_ids)

            if not (has_source_doc or has_valid_call):
                is_claim_valid = False
                break

        if is_claim_valid:
            valid_claims.append(claim)
        else:
            unsupported_claims.append(claim)

    return valid_claims, unsupported_claims
