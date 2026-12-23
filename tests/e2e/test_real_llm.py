"""Benchmark scenarios with a real LLM. These use API quota, so they only run when RUN_LLM_TESTS=1."""
from __future__ import annotations
import os

import httpx
import pytest
import yaml

from app.agent.llm import get_llm
from eval.run_eval import PROJECT_DIR, TimeoutASGITransport, load_all_scenarios, run_single_scenario

pytestmark = [
    pytest.mark.llm,
    pytest.mark.skipif(os.environ.get("RUN_LLM_TESTS") != "1", reason="set RUN_LLM_TESTS=1 to use a real LLM"),
]


@pytest.mark.parametrize("scenario", load_all_scenarios(), ids=lambda s: s["id"])
async def test_scenario_with_real_llm(scenario, tmp_path):
    from target_api.main import app

    spec = yaml.safe_load((PROJECT_DIR / "target_api/openapi.yaml").read_text(encoding="utf-8"))
    async with httpx.AsyncClient(transport=TimeoutASGITransport(app=app), base_url="http://testserver") as client:
        result = await run_single_scenario(scenario, get_llm, client, spec, str(tmp_path))

    assert result.passed_predicates, result.failed_predicate
    # Without this, a run whose LLM calls all failed would pass on the deterministic fallbacks
    assert result.llm_calls > result.llm_failures, result.llm_last_error
