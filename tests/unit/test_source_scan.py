import pytest
from pathlib import Path
from app.spec.source_scan import scan_source_code


SAMPLE_GIN_SOURCE = """
package main

import "github.com/gin-gonic/gin"

func SetupRouter() *gin.Engine {
    r := gin.Default()
    v1 := r.Group("/v1")
    {
        v1.GET("/restaurants/nearby", GetNearby)
        v1.GET("/restaurants/:id", GetRestaurant)
        v1.GET("/favorites", GetFavorites)
        v1.POST("/favorites", AddFavorite)
    }
    return r
}
"""


@pytest.mark.unit
def test_scan_gin_source(tmp_path):
    src_file = tmp_path / "main.go"
    src_file.write_text(SAMPLE_GIN_SOURCE)

    endpoints = scan_source_code(str(tmp_path))
    assert len(endpoints) >= 3

    paths = {(e.method, e.path) for e in endpoints}
    assert ("GET", "/v1/restaurants/nearby") in paths
    assert ("GET", "/v1/restaurants/{id}") in paths or ("GET", "/v1/restaurants/:id") in paths

    for ep in endpoints:
        for exp in ep.expectations.values():
            assert exp.basis == "inferred_source"
            assert "source" in exp.source_ref


@pytest.mark.unit
def test_scan_python_source(tmp_path):
    py_content = """
from fastapi import APIRouter
router = APIRouter()

@router.get("/v1/items")
def get_items():
    return []

@router.post("/v1/items")
def create_item():
    return {}
"""
    (tmp_path / "routes.py").write_text(py_content)
    endpoints = scan_source_code(str(tmp_path))
    assert len(endpoints) == 2
    paths = {(e.method, e.path) for e in endpoints}
    assert ("GET", "/v1/items") in paths
    assert ("POST", "/v1/items") in paths


@pytest.mark.unit
def test_scan_source_nonexistent_dir():
    assert scan_source_code("/nonexistent/path/here") == []

