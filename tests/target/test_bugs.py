import pytest


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("bug_id", [
    "BUG_RADIUS_MIN",
    "BUG_DISTANCE_STRING",
    "BUG_LAT_RANGE",
    "BUG_MISSING_LNG_500",
    "BUG_PAGE_DUP",
    "BUG_AUTH_BYPASS",
])
async def test_seeded_bug_present_when_enabled(target_api, bug_id):
    async with target_api(bugs=[bug_id]) as client:
        if bug_id == "BUG_RADIUS_MIN":
            # Radius <= 0 should be accepted with 200 when bug enabled
            res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=0")
            assert res.status_code == 200, f"{bug_id} should return 200 for radius=0"
            res2 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=-10")
            assert res2.status_code == 200, f"{bug_id} should return 200 for radius=-10"

        elif bug_id == "BUG_DISTANCE_STRING":
            # Distance returned as string instead of number
            res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=5000")
            assert res.status_code == 200
            data = res.json()
            assert len(data["items"]) > 0
            assert isinstance(data["items"][0]["distance"], str), f"{bug_id} should return distance as str"

        elif bug_id == "BUG_LAT_RANGE":
            # lat > 90 accepted with 200
            res = await client.get("/v1/restaurants/nearby?lat=95.0&lng=-122.4194")
            assert res.status_code == 200, f"{bug_id} should accept lat > 90 with 200"

        elif bug_id == "BUG_MISSING_LNG_500":
            # Missing lng returns 500 instead of 400
            res = await client.get("/v1/restaurants/nearby?lat=37.7749")
            assert res.status_code == 500, f"{bug_id} should return 500 when lng missing"

        elif bug_id == "BUG_PAGE_DUP":
            # Page 2 repeats the last item of page 1
            res1 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page=1&page_size=2")
            res2 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page=2&page_size=2")
            assert res1.status_code == 200 and res2.status_code == 200
            page1_items = res1.json()["items"]
            page2_items = res2.json()["items"]
            assert len(page1_items) >= 2 and len(page2_items) >= 1
            assert page1_items[-1]["id"] == page2_items[0]["id"], f"{bug_id} page 2 should repeat last item of page 1"

        elif bug_id == "BUG_AUTH_BYPASS":
            # GET /v1/favorites returns 200 without a token
            res = await client.get("/v1/favorites")
            assert res.status_code == 200, f"{bug_id} should return 200 without token"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("bug_id", [
    "BUG_RADIUS_MIN",
    "BUG_DISTANCE_STRING",
    "BUG_LAT_RANGE",
    "BUG_MISSING_LNG_500",
    "BUG_PAGE_DUP",
    "BUG_AUTH_BYPASS",
])
async def test_seeded_bug_absent_when_disabled(target_api, bug_id):
    # When no bugs enabled (clean), none of these behaviors appear
    async with target_api(bugs=[]) as client:
        if bug_id == "BUG_RADIUS_MIN":
            res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=0")
            assert res.status_code == 400
            res2 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=-10")
            assert res2.status_code == 400

        elif bug_id == "BUG_DISTANCE_STRING":
            res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&radius=5000")
            assert res.status_code == 200
            data = res.json()
            assert isinstance(data["items"][0]["distance"], (int, float))

        elif bug_id == "BUG_LAT_RANGE":
            res = await client.get("/v1/restaurants/nearby?lat=95.0&lng=-122.4194")
            assert res.status_code == 400

        elif bug_id == "BUG_MISSING_LNG_500":
            res = await client.get("/v1/restaurants/nearby?lat=37.7749")
            assert res.status_code == 400

        elif bug_id == "BUG_PAGE_DUP":
            res1 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page=1&page_size=2")
            res2 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194&page=2&page_size=2")
            assert res1.status_code == 200 and res2.status_code == 200
            page1_items = res1.json()["items"]
            page2_items = res2.json()["items"]
            assert page1_items[-1]["id"] != page2_items[0]["id"]

        elif bug_id == "BUG_AUTH_BYPASS":
            res = await client.get("/v1/favorites")
            assert res.status_code == 401
