import os
import glob
import yaml
import pytest

EXPECTED_SCENARIO_IDS = {
    # 9.1 Happy paths (5)
    "H01", "H02", "H03", "H04", "H05",
    # 9.2 Seeded bugs (6)
    "B01", "B02", "B03", "B04", "B05", "B06",
    # 9.3 Ambiguous cases (4)
    "A01", "A02", "A03", "A04",
    # 9.4 Injected tool failures (8)
    "F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08",
    # 9.5 Budget exhaustion (2)
    "X01", "X02",
}

VALID_CATEGORIES = {
    "happy_path",
    "seeded_bug",
    "ambiguous",
    "fault",
    "budget",
}


def test_all_25_scenarios_exist_and_unique():
    scenarios_dir = os.path.join(os.path.dirname(__file__), "../../eval/scenarios")
    files = glob.glob(os.path.join(scenarios_dir, "*.yaml")) + glob.glob(os.path.join(scenarios_dir, "*.yml"))
    
    assert len(files) == 25, f"Expected exactly 25 scenario files in eval/scenarios, found {len(files)}"

    loaded_ids = set()
    for file_path in files:
        with open(file_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            assert isinstance(data, dict), f"File {file_path} must parse into a YAML dict"
            sc_id = data.get("id")
            assert sc_id, f"Scenario {file_path} missing 'id'"
            assert sc_id not in loaded_ids, f"Duplicate scenario id '{sc_id}' in {file_path}"
            loaded_ids.add(sc_id)

    assert loaded_ids == EXPECTED_SCENARIO_IDS, f"Scenario IDs mismatch: {EXPECTED_SCENARIO_IDS ^ loaded_ids}"


def test_scenario_structure():
    scenarios_dir = os.path.join(os.path.dirname(__file__), "../../eval/scenarios")
    files = glob.glob(os.path.join(scenarios_dir, "*.yaml")) + glob.glob(os.path.join(scenarios_dir, "*.yml"))
    assert files, "No scenario files found"

    for file_path in files:
        with open(file_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            sc_id = data["id"]
            category = data.get("category")
            assert category in VALID_CATEGORIES, f"Scenario {sc_id} has invalid category '{category}'"

            assert "target" in data, f"Scenario {sc_id} missing 'target'"
            target = data["target"]
            assert "bugs" in target and isinstance(target["bugs"], list), f"Scenario {sc_id} target missing 'bugs' list"
            assert "faults" in target and isinstance(target["faults"], list), f"Scenario {sc_id} target missing 'faults' list"

            assert "inputs" in data, f"Scenario {sc_id} missing 'inputs'"
            assert "spec" in data["inputs"], f"Scenario {sc_id} inputs missing 'spec'"

            assert "config" in data, f"Scenario {sc_id} missing 'config'"
            assert "expect" in data, f"Scenario {sc_id} missing 'expect'"
            expect = data["expect"]
            assert "status" in expect, f"Scenario {sc_id} expect missing 'status'"


def test_yaml_files_match_generator():
    from scripts.generate_scenarios import SCENARIOS
    scenarios_dir = os.path.join(os.path.dirname(__file__), "../../eval/scenarios")
    for scenario in SCENARIOS:
        with open(os.path.join(scenarios_dir, f"{scenario['id']}.yaml"), encoding="utf-8") as f:
            assert yaml.safe_load(f) == scenario, f"{scenario['id']}.yaml is out of date"


def test_every_expectation_is_checked():
    from eval.predicates import SUPPORTED_EXPECTATIONS
    from scripts.generate_scenarios import SCENARIOS
    for scenario in SCENARIOS:
        assert set(scenario["expect"]) <= SUPPORTED_EXPECTATIONS, scenario["id"]
