import pytest
import httpx
import jsonschema
import yaml
from pathlib import Path


@pytest.fixture(scope="module")
def openapi_spec():
    spec_path = Path("target_api/openapi.yaml")
    assert spec_path.exists(), "target_api/openapi.yaml must exist"
    with open(spec_path, "r") as f:
        return yaml.safe_load(f)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_openapi_available(target_api):
    async with target_api() as client:
        res = await client.get("/openapi.json")
        assert res.status_code == 200
        data = res.json()
        assert "paths" in data


@pytest.mark.unit
@pytest.mark.asyncio
async def test_clean_nearby_conforms(target_api, openapi_spec):
    async with target_api() as client:
        # Valid request
        res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=5000&page=1&page_size=10")
        assert res.status_code == 200
        data = res.json()
        assert "items" in data
        assert "page" in data
        assert "total" in data
        assert isinstance(data["items"], list)
        if data["items"]:
            item = data["items"][0]
            assert isinstance(item["distance"], (int, float))


@pytest.mark.unit
@pytest.mark.asyncio
async def test_clean_validation_rejections(target_api):
    async with target_api() as client:
        # Invalid lat (< -90 or > 90)
        res = await client.get("/v1/restaurants/nearby?lat=95.0&lng=-122.4194")
        assert res.status_code == 400

        # Invalid radius (<= 0)
        res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=0")
        assert res.status_code == 400

        res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=-100")
        assert res.status_code == 400

        # Missing required lng
        res = await client.get("/v1/restaurants/nearby?lat=37.7749")
        assert res.status_code == 400


@pytest.mark.unit
@pytest.mark.asyncio
async def test_clean_auth_required(target_api):
    async with target_api() as client:
        # GET /v1/favorites without auth
        res = await client.get("/v1/favorites")
        assert res.status_code == 401

        # With auth
        res = await client.get("/v1/favorites", headers={"Authorization": "Bearer valid_token"})
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_clean_more_parameter_validations(target_api):
    async with target_api() as client:
        # Missing lat
        r = await client.get("/v1/restaurants/nearby?lng=-122.4194")
        assert r.status_code == 400

        # Non-numeric lat, lng
        r = await client.get("/v1/restaurants/nearby?lat=abc&lng=-122.4194")
        assert r.status_code == 400

        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=xyz")
        assert r.status_code == 400

        # Lng out of range
        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-190")
        assert r.status_code == 400

        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=190")
        assert r.status_code == 400

        # Lat < -90
        r = await client.get("/v1/restaurants/nearby?lat=-95&lng=-122.4194")
        assert r.status_code == 400

        # Radius non-numeric, > 50000
        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=abc")
        assert r.status_code == 400

        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=60000")
        assert r.status_code == 400

        # Page, page_size non-numeric or invalid
        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page=abc")
        assert r.status_code == 400

        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page=0")
        assert r.status_code == 400

        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page_size=0")
        assert r.status_code == 400

        r = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page_size=101")
        assert r.status_code == 400


@pytest.mark.unit
@pytest.mark.asyncio
async def test_clean_restaurant_by_id(target_api):
    async with target_api() as client:
        # Existing restaurant
        r = await client.get("/v1/restaurants/rest_001")
        assert r.status_code == 200
        data = r.json()
        assert data["id"] == "rest_001"
        assert "name" in data
        assert "distance" in data

        # Non-existing restaurant
        r_not_found = await client.get("/v1/restaurants/unknown_id")
        assert r_not_found.status_code == 404


@pytest.mark.unit
@pytest.mark.asyncio
async def test_clean_favorites_lifecycle(target_api):
    async with target_api() as client:
        auth_header = {"Authorization": "Bearer test_token"}

        # Unauthorized post
        r_unauth = await client.post("/v1/favorites", json={"restaurant_id": "rest_001"})
        assert r_unauth.status_code == 401

        # Authorized post
        r_post = await client.post("/v1/favorites", json={"restaurant_id": "rest_001"}, headers=auth_header)
        assert r_post.status_code == 201
        assert r_post.json()["restaurant_id"] == "rest_001"

        # Unauthorized delete
        r_del_unauth = await client.delete("/v1/favorites/fav_001")
        assert r_del_unauth.status_code == 401

        # Authorized delete
        r_del = await client.delete("/v1/favorites/fav_001", headers=auth_header)
        assert r_del.status_code == 200
        assert r_del.json() == {"status": "removed"}

