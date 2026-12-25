"""Follow one run and turn the agent's state updates into messages for the website."""
from __future__ import annotations
import asyncio
import json
from typing import Any, Dict, List, Optional

from app.agent.llm import VisitorLLM
from app.report.wording import explain
from app.validation.redact import redact_data
from target_api.bugs import match_finding


def _shorten(body: Any, depth: int = 0) -> Any:
    """Cut long lists and texts, which is enough to see what a response looks like."""
    if depth > 8:
        return "…"
    if isinstance(body, dict):
        items = list(body.items())
        rest = {"…": f"and {len(items) - 40} more"} if len(items) > 40 else {}
        return {key: _shorten(value, depth + 1) for key, value in items[:40]} | rest
    if isinstance(body, list):
        rest = len(body) - 2
        return [_shorten(item, depth + 1) for item in body[:2]] + ([f"and {rest} more"] if rest > 0 else [])
    if isinstance(body, str) and len(body) > 600:
        return body[:600] + "…"
    return body


def test_message(task: Any) -> Dict[str, Any]:
    case = task.test_case
    return {
        "id": task.id, "endpoint": task.endpoint, "category": task.category, "objective": task.objective,
        "status": task.status, "outcome": task.outcome, "note": task.note, "attempts": task.attempts,
        "follow_up": bool(task.parent_id),
        "field": case.mutated_field if case else None,
        "value": case.mutated_value if case else None,
        "query": case.query if case else {},
    }


class WebRun:
    """Holds the messages of one run, so that a page can reconnect. bugs is None for a visitor's own API."""

    def __init__(self, llm: VisitorLLM, bugs: Optional[List[str]] = None):
        self.bugs = bugs
        self.llm = llm
        self.messages: List[Dict[str, Any]] = []
        self.task: Optional[asyncio.Task] = None
        self._sent: Dict[str, str] = {}
        self._findings: Dict[str, Any] = {}
        self._evidence: Dict[str, Any] = {}

    @property
    def finished(self) -> bool:
        return bool(self.messages) and self.messages[-1]["type"] == "done"

    def _send(self, kind: str, data: Dict[str, Any], key: Optional[str] = None) -> None:
        """Add a message. One with a key is skipped if nothing changed since the last one with that key."""
        message = {"type": kind, **redact_data(data)}
        if key:
            text = json.dumps(message, default=str)
            if self._sent.get(key) == text:
                return
            self._sent[key] = text
        self.messages.append(message)

    def on_update(self, update: Dict[str, Any]) -> None:
        for changes in update.values():
            if not changes:
                continue
            for evidence in (changes.get("tool_evidence") or {}).values():
                self._evidence[evidence.subtask_id] = evidence
            for entry in changes.get("decision_log") or []:
                self._send("step", {
                    "node": entry.node, "test": entry.subtask_id, "decision": entry.decision,
                    "reason": entry.reason, **self._llm_status(),
                })
            for task in (changes.get("plan") or {}).values():
                self._send("test", self._test(task), key=task.id)
            for finding in (changes.get("findings") or {}).values():
                self._findings[finding.id] = finding
                title, expected, actual = explain(finding)
                self._send("finding", {
                    "id": finding.id, "bug": match_finding(finding, self.bugs or []), "status": finding.status,
                    "severity": finding.severity, "classification": finding.classification,
                    "endpoint": finding.endpoint, "parameter": finding.parameter,
                    "title": title, "expected": expected, "actual": actual, "repro": finding.repro,
                }, key=finding.id)

    def _llm_status(self) -> Dict[str, Any]:
        return {"llm": {"calls": self.llm.calls, "failures": self.llm.failures, "problem": self.llm.problem}}

    def _test(self, task: Any) -> Dict[str, Any]:
        data = test_message(task)
        evidence = self._evidence.get(task.id)
        if evidence:
            response = evidence.response or {}
            data["request"] = {k: evidence.request.get(k) for k in ("method", "url", "query")}
            data["response"] = {"status": response.get("status"), "body": _shorten(response.get("body"))}
            data["checks"] = [check.model_dump() for check in evidence.checks]
        return data

    def finish(self, status: str, stop_reason: Optional[str]) -> None:
        found: Dict[str, str] = {}
        for finding in self._findings.values():
            bug = match_finding(finding, self.bugs or [])
            if bug and finding.status != "inconclusive":
                found[bug] = finding.status
        self._send("done", {
            "status": status, "stop_reason": stop_reason,
            "score": None if self.bugs is None else [{"bug": bug, "result": found.get(bug)} for bug in self.bugs],
            **self._llm_status(),
        })
