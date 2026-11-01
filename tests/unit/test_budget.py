import time
import pytest
from app.agent.state import Budget
from app.agent.budget import budget_exhausted


@pytest.mark.unit
def test_budget_step_boundary():
    # max_steps = 10
    # Exactly one unit before (9): None
    state = {
        "budget": Budget(
            max_steps=10,
            max_tool_calls=20,
            max_replans=5,
            max_wall_clock_s=600,
            steps_used=9,
            tool_calls_used=0,
            started_at=time.time(),
        )
    }
    assert budget_exhausted(state) is None

    # At exact boundary (10): step_budget
    state["budget"].steps_used = 10
    assert budget_exhausted(state) == "step_budget"

    # Beyond boundary (11): step_budget
    state["budget"].steps_used = 11
    assert budget_exhausted(state) == "step_budget"


@pytest.mark.unit
def test_budget_tool_call_boundary():
    # max_tool_calls = 5
    state = {
        "budget": Budget(
            max_steps=50,
            max_tool_calls=5,
            max_replans=5,
            max_wall_clock_s=600,
            steps_used=1,
            tool_calls_used=4,
            started_at=time.time(),
        )
    }
    assert budget_exhausted(state) is None

    # At exact boundary (5)
    state["budget"].tool_calls_used = 5
    assert budget_exhausted(state) == "tool_call_budget"


@pytest.mark.unit
def test_budget_wall_clock_boundary():
    now = time.time()
    # max_wall_clock_s = 60
    # 59 seconds ago -> not exhausted
    state = {
        "budget": Budget(
            max_steps=50,
            max_tool_calls=50,
            max_replans=5,
            max_wall_clock_s=60,
            steps_used=1,
            tool_calls_used=1,
            started_at=now - 59.0,
        )
    }
    assert budget_exhausted(state) is None

    # 60.1 seconds ago -> wall_clock
    state["budget"].started_at = now - 60.1
    assert budget_exhausted(state) == "wall_clock"


@pytest.mark.unit
def test_budgeted_decorator_sync():
    from app.agent.budget import budgeted

    state = {
        "budget": Budget(
            max_steps=10,
            max_tool_calls=10,
            max_replans=5,
            max_wall_clock_s=60,
            steps_used=0,
        )
    }

    @budgeted
    def sync_node(s):
        return {"result": "ok"}

    res = sync_node(state)
    assert res == {"result": "ok"}
    assert state["budget"].steps_used == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_budgeted_decorator_async():
    from app.agent.budget import budgeted

    state = {
        "budget": Budget(
            max_steps=10,
            max_tool_calls=10,
            max_replans=5,
            max_wall_clock_s=60,
            steps_used=2,
        )
    }

    @budgeted
    async def async_node(s):
        return {"async": True}

    res = await async_node(state)
    assert res == {"async": True}
    assert state["budget"].steps_used == 3

