import pytest
from app.validation.semantic import SemanticVerdict, evaluate_semantic_check
from app.agent.state import Evidence, SubTask, Expectation, CheckResult
from tests.conftest import FakeChatModel


@pytest.mark.unit
def test_semantic_verdict_model():
    verdict = SemanticVerdict(
        answers_subtask=True,
        supports_claim=True,
        rationale="The response contains restaurant items satisfying the proximity search.",
        evidence_ids=["e_0001"],
    )
    assert verdict.answers_subtask is True
    assert verdict.supports_claim is True
    assert verdict.rationale
    assert verdict.evidence_ids == ["e_0001"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_semantic_check_answers_task():
    subtask = SubTask(
        id="t_001",
        endpoint="GET /v1/restaurants/nearby",
        category="normal",
        objective="Verify nearby restaurants list matches user location",
        priority=1,
    )
    evidence = Evidence(
        evidence_id="e_0001",
        call_id="c_0001",
        subtask_id="t_001",
        request={"method": "GET", "path": "/v1/restaurants/nearby"},
        response={"status": 200, "body": {"items": [{"name": "Restaurant A"}]}},
        checks=[CheckResult(name="status_code", passed=True, detail="200 in [200]")],
    )

    fake_verdict = SemanticVerdict(
        answers_subtask=True,
        supports_claim=True,
        rationale="Response body contains nearby items as expected",
        evidence_ids=["e_0001"],
    )
    fake_llm = FakeChatModel(queue=[fake_verdict])

    result = await evaluate_semantic_check(subtask, evidence, llm=fake_llm)
    assert isinstance(result, SemanticVerdict)
    assert result.answers_subtask is True
    assert result.evidence_ids == ["e_0001"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_semantic_check_fails_to_answer():
    subtask = SubTask(
        id="t_002",
        endpoint="GET /v1/restaurants/nearby",
        category="normal",
        objective="Verify nearby restaurants response",
        priority=1,
    )
    # Evidence has valid 200 but body contains completely unrelated content
    evidence = Evidence(
        evidence_id="e_0002",
        call_id="c_0002",
        subtask_id="t_002",
        request={"method": "GET", "path": "/v1/restaurants/nearby"},
        response={"status": 200, "body": {"error": "unrelated"}},
        checks=[CheckResult(name="status_code", passed=True, detail="200 in [200]")],
    )

    fake_verdict = SemanticVerdict(
        answers_subtask=False,
        supports_claim=False,
        rationale="Response returned unrelated content",
        evidence_ids=["e_0002"],
    )
    fake_llm = FakeChatModel(queue=[fake_verdict])

    result = await evaluate_semantic_check(subtask, evidence, llm=fake_llm)
    assert result.answers_subtask is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_semantic_check_no_llm_fallback():
    subtask = SubTask(
        id="t_003",
        endpoint="GET /v1/restaurants/nearby",
        category="normal",
        objective="Verify fallback",
        priority=1,
    )
    evidence = Evidence(
        evidence_id="e_0003",
        call_id="c_0003",
        subtask_id="t_003",
        request={"method": "GET", "path": "/v1/restaurants/nearby"},
        response={"status": 200, "body": {}},
        checks=[],
    )
    res = await evaluate_semantic_check(subtask, evidence, llm=None)
    assert res.answers_subtask is True
    assert res.evidence_ids == ["e_0003"]



@pytest.mark.unit
async def test_secrets_in_a_response_are_not_sent_to_the_model():
    prompts = []

    class Model:
        def with_structured_output(self, schema):
            return self

        async def ainvoke(self, prompt):
            prompts.append(prompt)
            return SemanticVerdict(answers_subtask=True, supports_claim=True, rationale="ok")

    response = {
        "status": 200, "headers": {"set-cookie": "sid=cookie-secret", "content-type": "application/json"},
        "body": {"access_token": "token-secret", "email": "ada@example.com", "name": "Corner Shop"},
    }
    evidence = Evidence(evidence_id="ev_1", tool="http_request", status="ok", response=response)
    subtask = SubTask(id="t1", endpoint="GET /me", category="normal", objective="Check the profile")
    await evaluate_semantic_check(subtask, evidence, llm=Model())
    assert "Corner Shop" in prompts[0]
    assert not [secret for secret in ("cookie-secret", "token-secret", "ada@example.com") if secret in prompts[0]]
