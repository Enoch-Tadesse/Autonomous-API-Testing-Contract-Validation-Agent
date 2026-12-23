"""The benchmark is only useful if it fails when the agent or the target misbehaves."""
from __future__ import annotations
import copy
import json

import httpx
import pytest
import yaml

from eval.run_eval import (
    PROJECT_DIR,
    MockChatModel,
    TimeoutASGITransport,
    check_llm,
    load_all_scenarios,
    render_report_markdown,
    run_single_scenario,
)
from eval.metrics import compute_metrics

SCENARIOS = {s["id"]: s for s in load_all_scenarios()}


async def run(scenario, tmp_path, llm=MockChatModel):
    from target_api.main import app
    spec = yaml.safe_load((PROJECT_DIR / "target_api/openapi.yaml").read_text())
    async with httpx.AsyncClient(transport=TimeoutASGITransport(app=app), base_url="http://testserver") as client:
        return await run_single_scenario(scenario, llm, client, spec, str(tmp_path))


async def test_happy_path_fails_when_the_target_is_broken(tmp_path):
    scenario = copy.deepcopy(SCENARIOS["H01"])
    assert (await run(scenario, tmp_path)).passed_predicates
    scenario["target"]["faults"] = ["FAULT_EMPTY_200"]
    result = await run(scenario, tmp_path)
    assert not result.passed_predicates
    assert "runnable test" in result.failed_predicate


async def test_happy_path_fails_when_the_target_has_a_bug(tmp_path):
    scenario = copy.deepcopy(SCENARIOS["H01"])
    scenario["target"]["bugs"] = ["BUG_LAT_RANGE"]
    assert not (await run(scenario, tmp_path)).passed_predicates


async def test_bug_scenario_fails_when_there_is_no_bug_to_find(tmp_path):
    scenario = copy.deepcopy(SCENARIOS["B01"])
    scenario["target"]["bugs"] = []
    assert "Missing confirmed finding" in (await run(scenario, tmp_path)).failed_predicate


async def test_recovery_scenario_fails_without_a_failure_to_recover_from(tmp_path):
    scenario = copy.deepcopy(SCENARIOS["F06"])
    scenario["tool_faults"] = []
    scenario["inputs"]["seed_tasks"] = []
    assert "recover" in (await run(scenario, tmp_path)).failed_predicate


async def test_unknown_expectations_are_rejected(tmp_path):
    scenario = copy.deepcopy(SCENARIOS["H01"])
    scenario["expect"]["typo"] = True
    with pytest.raises(ValueError, match="typo"):
        await run(scenario, tmp_path)


async def test_report_discloses_llm_failures_and_uses_recorded_traces(tmp_path):
    class BrokenModel:
        def with_structured_output(self, schema):
            raise RuntimeError("quota exceeded")

    result = await run(SCENARIOS["X01"], tmp_path, llm=BrokenModel)
    assert result.llm_failures == result.llm_calls > 0
    meta = {"model": "test", "mock": False, "date": "today", "commit": "abc", "runs": 1}
    report = render_report_markdown(compute_metrics([result]), {"X01": [result]}, meta)
    assert f"{result.llm_failures} LLM calls failed" in report
    assert result.trace[-1]["reason"] in report
    json.dumps(result.model_dump())


async def test_benchmark_stops_when_the_llm_is_not_usable():
    class InvalidKey:
        async def ainvoke(self, prompt):
            raise RuntimeError("API key not valid")

    with pytest.raises(SystemExit, match="API key not valid"):
        await check_llm(InvalidKey)
