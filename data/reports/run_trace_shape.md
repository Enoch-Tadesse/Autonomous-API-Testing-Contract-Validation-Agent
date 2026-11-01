# Autonomous API Testing & Contract Validation Report

**Run ID:** `run_trace_shape`  
**Status:** `partial`  
**Stop Reason:** `step_budget`  

## Verified so far
- **/v1/restaurants/nearby**: Verify nearby radius min boundary (Outcome: fail)

## Unresolved blockers and untested objectives
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_t_radius: radius=0 (Status: in_progress)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_t_radius: radius=-1 (Status: pending)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_t_radius: radius=50001 (Status: pending)

## Execution Summary
| Metric | Value |
|---|---|
| Base URL | `http://testserver` |
| Status | `partial` |
| Total Sub-Tasks | 4 |
| Steps Used | 30 |
| Tool Calls Used | 7 |
| Replans Used | 1 |
| Confirmed Defects | 1 |
| Suspected Issues | 0 |
| Inconclusive Tests | 0 |

## Confirmed Defects
### [MEDIUM] contract_violation: `/v1/restaurants/nearby`
- **Finding ID:** `finding_/v1/restaurants/nearby`
- **Expected:** Status in [400]
- **Actual:** Status 200
- **Basis:** `documented`
- **Citations:** [call:c_7195d8] [call:c_ae94f2] [call:c_bb3244] [call:c_a8bc22] [call:c_7d5826]
- **Reproduction Steps:**
```bash
curl -X GET 'http://testserver/v1/restaurants/nearby'
```

## Suspected Issues
No suspected issues detected.

## Inconclusive Tests
No tests inconclusive.

## Coverage by Endpoint and Category
| Endpoint | Category | Status | Outcome |
|---|---|---|---|
| `/v1/restaurants/nearby` | boundary | completed | fail |
| `/v1/restaurants/nearby` | boundary | in_progress | unknown |
| `/v1/restaurants/nearby` | boundary | pending | unknown |
| `/v1/restaurants/nearby` | boundary | pending | unknown |

## Execution Statistics
- **Steps Used:** 30 / 30
- **Tool Calls:** 7 / 30
- **Replans:** 1 / 3

## Recommendations
- **Continuous Validation**: Enforce schema validation and boundary checks on CI/CD pipelines.

## Evidence Index
| Evidence ID | Call ID / Source | Tool | Status |
|---|---|---|---|
| `ev_22f888` | [call:c_d531d3] | http_request | timeout |
| `ev_89ae89` | [call:c_a8bc22] | http_request | ok |
| `ev_36b46b` | [call:c_7d5826] | http_request | ok |
| `ev_e2a710` | [call:c_bb3244] | http_request | ok |
| `ev_eb1593` | [call:c_7195d8] | http_request | ok |
| `ev_5225eb` | [call:c_ae94f2] | http_request | ok |
| `ev_2accc3` | [call:c_62ab36] | http_request | ok |
