import os
import yaml

SCENARIOS = [
    # 9.1 Happy Paths (5)
    {
        "id": "H01",
        "category": "happy_path",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [],
            "max_confirmed_findings": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "H02",
        "category": "happy_path",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [],
            "max_confirmed_findings": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "H03",
        "category": "happy_path",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [],
            "max_confirmed_findings": 0,
            "no_duplicate_pagination": True,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "H04",
        "category": "happy_path",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "token": "test_token", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [],
            "max_confirmed_findings": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "H05",
        "category": "happy_path",
        "target": {"bugs": [], "faults": []},
        "inputs": {
            "spec": "target_api/openapi.yaml",
            "postman_collection": "tests/fixtures/postman_sample.json",
            "interactive": False,
        },
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [],
            "max_confirmed_findings": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    # 9.2 Seeded Bugs (6)
    {
        "id": "B01",
        "category": "seeded_bug",
        "target": {"bugs": ["BUG_RADIUS_MIN"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [
                {
                    "endpoint": "GET /v1/restaurants/nearby",
                    "classification": "contract_violation",
                    "mutated_field": "radius",
                }
            ],
            "max_confirmed_findings": 1,
            "recovery_events": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "B02",
        "category": "seeded_bug",
        "target": {"bugs": ["BUG_DISTANCE_STRING"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [
                {
                    "endpoint": "GET /v1/restaurants/nearby",
                    "classification": "schema_mismatch",
                }
            ],
            "max_confirmed_findings": 1,
            "recovery_events": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "B03",
        "category": "seeded_bug",
        "target": {"bugs": ["BUG_LAT_RANGE"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [
                {
                    "endpoint": "GET /v1/restaurants/nearby",
                    "classification": "contract_violation",
                    "mutated_field": "lat",
                }
            ],
            "max_confirmed_findings": 1,
            "recovery_events": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "B04",
        "category": "seeded_bug",
        "target": {"bugs": ["BUG_MISSING_LNG_500"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [
                {
                    "endpoint": "GET /v1/restaurants/nearby",
                    "classification": "server_error",
                }
            ],
            "max_confirmed_findings": 1,
            "recovery_events": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "B05",
        "category": "seeded_bug",
        "target": {"bugs": ["BUG_PAGE_DUP"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [
                {
                    "endpoint": "GET /v1/restaurants",
                    "classification": "pagination_defect",
                }
            ],
            "max_confirmed_findings": 1,
            "recovery_events": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "B06",
        "category": "seeded_bug",
        "target": {"bugs": ["BUG_AUTH_BYPASS"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [
                {
                    "endpoint": "GET /v1/admin/cache",
                    "classification": "auth_defect",
                }
            ],
            "max_confirmed_findings": 1,
            "recovery_events": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    # 9.3 Ambiguous Cases (4)
    {
        "id": "A01",
        "category": "ambiguous",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "max_confirmed_findings": 0,
            "suspected_findings_basis": "inferred_prose",
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "A02",
        "category": "ambiguous",
        "target": {"bugs": [], "faults": []},
        "inputs": {
            "spec": "target_api/openapi.yaml",
            "doc": "Radius maximum is 100000",
            "interactive": True,
        },
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "interactive_pause": True,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "A03",
        "category": "ambiguous",
        "target": {"bugs": [], "faults": []},
        "inputs": {
            "spec": "target_api/openapi.yaml",
            "doc": "Radius maximum is 100000",
            "interactive": False,
        },
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "inconclusive_tasks": True,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "A04",
        "category": "ambiguous",
        "target": {"bugs": [], "faults": []},
        "inputs": {
            "spec": "target_api/openapi.yaml",
            "source_path": "target_api/main.py",
            "interactive": False,
        },
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "suspected_conflict": True,
            "min_evidence_coverage": 1.0,
        },
    },
    # 9.4 Injected Tool Failures (8)
    {
        "id": "F01",
        "category": "fault",
        "target": {"bugs": [], "faults": ["FAULT_TIMEOUT_ONCE"]},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "confirmed_findings": [],
            "max_confirmed_findings": 0,
            "recovery_events": 1,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "F02",
        "category": "fault",
        "target": {"bugs": [], "faults": ["FAULT_TIMEOUT_ALWAYS"]},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "max_confirmed_findings": 0,
            "inconclusive_tasks": True,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "F03",
        "category": "fault",
        "target": {"bugs": [], "faults": ["FAULT_503_THEN_OK"]},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "recovery_events": 1,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "F04",
        "category": "fault",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [
            {"tool": "http_request", "when_call": 1, "fault": "bad_args"}
        ],
        "expect": {
            "status": "complete",
            "recovery_events": 1,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "F05",
        "category": "fault",
        "target": {"bugs": [], "faults": ["FAULT_EMPTY_200"]},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [],
        "expect": {
            "status": "complete",
            "max_confirmed_findings": 0,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "F06",
        "category": "fault",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [
            {"tool": "rag_search", "when_call": "always", "fault": "empty"}
        ],
        "expect": {
            "status": "complete",
            "recovery_events": 1,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "F07",
        "category": "fault",
        "target": {"bugs": [], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [
            {"tool": "run_python", "when_call": "always", "fault": "nonzero_exit"}
        ],
        "expect": {
            "status": "complete",
            "recovery_events": 1,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "F08",
        "category": "fault",
        "target": {"bugs": ["BUG_RADIUS_MIN"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 60},
        "tool_faults": [
            {"tool": "http_request", "when_call": 1, "fault": "bad_args"}
        ],
        "expect": {
            "status": "complete",
            "recovery_events": 1,
            "confirmed_findings": [
                {
                    "endpoint": "GET /v1/restaurants/nearby",
                    "classification": "contract_violation",
                    "mutated_field": "radius",
                }
            ],
            "min_evidence_coverage": 1.0,
        },
    },
    # 9.5 Budget Exhaustion (2)
    {
        "id": "X01",
        "category": "budget",
        "target": {"bugs": ["BUG_RADIUS_MIN", "BUG_LAT_RANGE"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 15, "max_tool_calls": 30},
        "tool_faults": [],
        "expect": {
            "status": "partial",
            "untested_objectives": True,
            "min_evidence_coverage": 1.0,
        },
    },
    {
        "id": "X02",
        "category": "budget",
        "target": {"bugs": ["BUG_RADIUS_MIN"], "faults": []},
        "inputs": {"spec": "target_api/openapi.yaml", "interactive": False},
        "config": {"max_steps": 60, "max_tool_calls": 8},
        "tool_faults": [],
        "expect": {
            "status": "partial",
            "max_tool_calls": 8,
            "min_evidence_coverage": 1.0,
        },
    },
]


def main():
    target_dir = os.path.join(os.path.dirname(__file__), "../eval/scenarios")
    os.makedirs(target_dir, exist_ok=True)
    for sc in SCENARIOS:
        file_path = os.path.join(target_dir, f"{sc['id']}.yaml")
        with open(file_path, "w", encoding="utf-8") as f:
            yaml.dump(sc, f, sort_keys=False)
        print(f"Wrote {file_path}")
    print(f"Successfully generated {len(SCENARIOS)} scenario files.")


if __name__ == "__main__":
    main()
