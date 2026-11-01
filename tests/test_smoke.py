import importlib
import pytest


def test_import_app():
    import app
    assert app is not None


def test_import_target_api():
    import target_api
    assert target_api is not None


def test_pytest_markers_registered(pytestconfig):
    known_markers = {
        "unit",
        "tool",
        "graph",
        "persist",
        "api",
        "llm",
        "eval",
    }
    ini_markers = pytestconfig.getini("markers")
    ini_marker_names = {m.split(":")[0].split("(")[0].strip() for m in ini_markers}
    for marker in known_markers:
        assert marker in ini_marker_names, f"Marker {marker} not in pytest.ini"
