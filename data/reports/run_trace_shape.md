# Autonomous API Testing & Contract Validation Report

**Run ID:** `run_trace_shape`  
**Status:** `partial`  
**Stop Reason:** `step_budget`  

## Verified so far
- **/v1/restaurants/nearby**: Verify nearby radius min boundary (Outcome: fail)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_t_radius: radius=0 (Outcome: fail)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_t_radius: radius=-1 (Outcome: fail)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_t_radius: radius=50001 (Outcome: pass)

## Unresolved blockers and untested objectives
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_followup_hyp_hyp_t_radius_0: radius=0 (Status: in_progress)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_followup_hyp_hyp_t_radius_0: radius=-1 (Status: pending)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_followup_hyp_hyp_t_radius_0: radius=50001 (Status: pending)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_followup_hyp_hyp_t_radius_-1: radius=0 (Status: pending)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_followup_hyp_hyp_t_radius_-1: radius=-1 (Status: pending)
- **/v1/restaurants/nearby**: Follow-up for hypothesis hyp_followup_hyp_hyp_t_radius_-1: radius=50001 (Status: pending)

## Execution Summary
| Metric | Value |
|---|---|
| Base URL | `http://testserver` |
| Status | `partial` |
| Total Sub-Tasks | 10 |
| Steps Used | 30 |
| Tool Calls Used | 12 |
| Replans Used | 3 |
| Confirmed Defects | 1 |
| Suspected Issues | 0 |
| Inconclusive Tests | 0 |

## Confirmed Defects
### [MEDIUM] contract_violation: `/v1/restaurants/nearby`
- **Finding ID:** `finding_/v1/restaurants/nearby_contract_violation`
- **Expected:** Status in [400]
- **Actual:** Status 200
- **Basis:** `documented`
- **Citations:** [call:c_4fc873] [call:c_550099] [call:c_87a2fb] [call:c_493479] [call:c_077a44] [call:c_4d2d65] [call:c_c40362] [call:c_c32620] [call:c_63575f] [call:c_d048f9]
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
| `/v1/restaurants/nearby` | boundary | completed | fail |
| `/v1/restaurants/nearby` | boundary | completed | fail |
| `/v1/restaurants/nearby` | boundary | completed | pass |
| `/v1/restaurants/nearby` | boundary | in_progress | unknown |
| `/v1/restaurants/nearby` | boundary | pending | unknown |
| `/v1/restaurants/nearby` | boundary | pending | unknown |
| `/v1/restaurants/nearby` | boundary | pending | unknown |
| `/v1/restaurants/nearby` | boundary | pending | unknown |
| `/v1/restaurants/nearby` | boundary | pending | unknown |

## Execution Statistics
- **Steps Used:** 30 / 30
- **Tool Calls:** 12 / 30
- **Replans:** 3 / 3

## Recommendations
- **Continuous Validation**: Enforce schema validation and boundary checks on CI/CD pipelines.

## Evidence Index
| Evidence ID | Call ID / Source | Tool | Status |
|---|---|---|---|
| `ev_93a134` | [call:c_badd93] | http_request | timeout |
| `ev_a1f085` | [call:c_4d2d65] | http_request | ok |
| `ev_5c64f7` | [call:c_493479] | http_request | ok |
| `ev_949441` | [call:c_c32620] | http_request | ok |
| `ev_3a1117` | [call:c_550099] | http_request | ok |
| `ev_cbaed2` | [call:c_c40362] | http_request | ok |
| `ev_ae85c7` | [call:c_d048f9] | http_request | ok |
| `ev_bcdc8f` | [call:c_077a44] | http_request | ok |
| `ev_eb2b0d` | [call:c_4fc873] | http_request | ok |
| `ev_c7fba2` | [call:c_dab9f2] | http_request | ok |
| `ev_df0457` | [call:c_87a2fb] | http_request | ok |
| `ev_491814` | [call:c_63575f] | http_request | ok |
