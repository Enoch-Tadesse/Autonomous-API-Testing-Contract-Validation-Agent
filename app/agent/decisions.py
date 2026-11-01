from __future__ import annotations
import time
from typing import Callable, Optional
from app.agent.state import AgentState, DecisionLogEntry, NodeName, RouteDecision


def log_decision(
    state: AgentState,
    node: NodeName,
    decider: Callable[[AgentState], RouteDecision],
    subtask_id: Optional[str] = None,
) -> DecisionLogEntry:
    route = decider(state)
    b = state.get("budget")
    step = b.steps_used if b else len(state.get("decision_log", [])) + 1
    task_id = subtask_id or state.get("current_task_id")
    entry = DecisionLogEntry(
        step=step,
        node=node,
        subtask_id=task_id,
        decision=route.decision,
        reason=route.reason,
        next_node=route.next_node,
        ts=time.time(),
    )
    run_id = state.get("run_id")
    if run_id:
        cfg = state.get("config") or {}
        db_path = cfg.get("db_path", "data/app.sqlite")
        try:
            from app.db import save_decision
            save_decision(
                run_id=run_id,
                step=step,
                node=node,
                decision=route.decision,
                reason=route.reason,
                next_node=route.next_node,
                ts=entry.ts,
                db_path=db_path,
            )
        except Exception:
            pass
    return entry
