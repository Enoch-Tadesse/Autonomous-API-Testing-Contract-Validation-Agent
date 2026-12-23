# Evaluation Report

- **Model:** deterministic mock
- **Date:** 2026-12-23
- **Commit:** 2361292
- **Scenarios:** 25, 1 run(s) each
- **LLM calls:** 928, of which 0 failed

> These results use a deterministic mock model. They measure the agent's planning, checks and
> recovery logic, not the quality of an LLM.

## Metrics

| Metric | Target | Result | Status |
|---|---|---|---|
| Scenario success | ≥ 85% | 100.0% | PASS |
| Bug detection | ≥ 100% | 100.0% | PASS |
| False positives | ≤ 0% | 0.0% | PASS |
| Self-correction recovery | ≥ 80% | 100.0% | PASS |
| Tool failure recovery | ≥ 80% | 100.0% | PASS |
| Evidence coverage | ≥ 100% | 100.0% | PASS |
| Citation validity | ≥ 100% | 100.0% | PASS |
| Budget safety | ≥ 100% | 100.0% | PASS |

Runs used 81.2 steps on average, or 2.12 per test. A test takes at least two steps: one to run it and one to check it.

Bug detection leaves out the budget scenarios, which stop early on purpose. Recovery rates leave out
scenarios with a permanent fault, where the right outcome is an inconclusive test.

## Scenarios

| Scenario | Category | Passed | Tests passed / run | Steps | Time | Note |
|---|---|---|---|---|---|---|
| A01 | ambiguous | 1/1 | 40 / 43 | 100 | 0.8s |  |
| A02 | ambiguous | 1/1 | 40 / 40 | 83 | 0.8s |  |
| A03 | ambiguous | 1/1 | 39 / 39 | 79 | 0.8s |  |
| A04 | ambiguous | 1/1 | 40 / 40 | 81 | 0.9s |  |
| B01 | seeded_bug | 1/1 | 40 / 43 | 92 | 0.9s |  |
| B02 | seeded_bug | 1/1 | 27 / 46 | 100 | 1.5s |  |
| B03 | seeded_bug | 1/1 | 40 / 43 | 92 | 0.9s |  |
| B04 | seeded_bug | 1/1 | 39 / 40 | 85 | 0.8s |  |
| B05 | seeded_bug | 1/1 | 39 / 40 | 83 | 1.3s |  |
| B06 | seeded_bug | 1/1 | 38 / 40 | 85 | 1.5s |  |
| F01 | fault | 1/1 | 40 / 40 | 83 | 1.4s |  |
| F02 | fault | 1/1 | 36 / 40 | 97 | 3.8s |  |
| F03 | fault | 1/1 | 40 / 40 | 85 | 0.8s |  |
| F04 | fault | 1/1 | 40 / 40 | 82 | 0.7s |  |
| F05 | fault | 1/1 | 0 / 40 | 93 | 0.7s |  |
| F06 | fault | 1/1 | 41 / 41 | 89 | 0.8s |  |
| F07 | fault | 1/1 | 41 / 41 | 89 | 0.6s |  |
| F08 | fault | 1/1 | 40 / 43 | 93 | 1.0s |  |
| H01 | happy_path | 1/1 | 40 / 40 | 81 | 0.7s |  |
| H02 | happy_path | 1/1 | 40 / 40 | 81 | 0.7s |  |
| H03 | happy_path | 1/1 | 40 / 40 | 81 | 0.9s |  |
| H04 | happy_path | 1/1 | 40 / 40 | 81 | 1.2s |  |
| H05 | happy_path | 1/1 | 42 / 42 | 85 | 0.9s |  |
| X01 | budget | 1/1 | 7 / 7 | 15 | 0.3s |  |
| X02 | budget | 1/1 | 7 / 8 | 16 | 0.2s |  |

## Recorded traces

Excerpts from the decision logs of these runs.

### F01: recovering from a timeout

| Node | Task | Decision | Reason | Next |
|---|---|---|---|---|
| planner | t_001 | execute_task | Active subtask ready for tool execution | executor |
| executor | t_001 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_001 | retry_adjusted_args | Critique suggested retry_same; retry 1 of 2 | executor |
| executor | t_001 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_035 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_035 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_037 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_037 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_002 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_002 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_036 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_036 | validate_execution | Tool execution completed; proceeding to validation | validator |

### B01: confirming a defect with follow-up tests

| Node | Task | Decision | Reason | Next |
|---|---|---|---|---|
| validator | t_019 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_019 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_019 | retry_adjusted_args | Critique suggested retry_same; retry 1 of 2 | executor |
| executor | t_019 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_019 | retry_adjusted_args | Critique suggested retry_same; retry 2 of 2 | executor |
| executor | t_019 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_020 | replan | Replanning requested (replans used: 0/3) | planner |
| planner | t_020 | execute_task | Active subtask ready for tool execution | executor |
| executor | t_020 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_021 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_021 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_022 | next_task | Task finished; proceeding to next pending task | executor |

### X01: stopping when the step budget runs out

| Node | Task | Decision | Reason | Next |
|---|---|---|---|---|
| validator | t_037 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_037 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_002 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_002 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_036 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_036 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_038 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_038 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_003 | next_task | Task finished; proceeding to next pending task | executor |
| executor | t_003 | validate_execution | Tool execution completed; proceeding to validation | validator |
| validator | t_004 | budget_exhausted | Execution budget exhausted: step_budget | synthesizer |
| synthesizer | t_004 | synthesize_report | Rendered cited validation report and concluded run | synthesizer |
