import pytest
from pydantic import BaseModel
from app.tools.registry import TOOL_REGISTRY, FALLBACKS, get_tool, get_categories


@pytest.mark.tool
def test_fallback_table_matches_spec():
    expected_fallbacks = {
        "rag_search": ["web_search"],
        "web_search": ["rag_search"],
        "run_python": ["deterministic_generators"],
        "sys_inspect": ["read_file"],
        "query_results_db": ["run_python"],
        "http_request": [],
    }
    assert FALLBACKS == expected_fallbacks


@pytest.mark.tool
def test_every_tool_has_model_and_timeout():
    for name, spec in TOOL_REGISTRY.items():
        assert spec.name == name
        assert spec.argument_model is not None
        assert issubclass(spec.argument_model, BaseModel)
        assert spec.timeout_s > 0
        assert spec.category in ("function_calling", "search", "code_and_compute", "rag", "system", "validation")


@pytest.mark.tool
def test_all_five_categories_represented():
    categories = get_categories()
    for cat in ("function_calling", "search", "code_and_compute", "rag", "system"):
        tools = [t for t in TOOL_REGISTRY.values() if t.category == cat]
        assert len(tools) >= 1, f"Category {cat} must have at least 1 registered tool"
