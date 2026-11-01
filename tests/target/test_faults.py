import asyncio
import pytest
import httpx
import time


@pytest.mark.unit
@pytest.mark.asyncio
async def test_admin_reset(target_api):
    async with target_api() as client:
        res = await client.post("/__admin/reset")
        assert res.status_code == 200
        assert res.json() == {"status": "ok"}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fault_timeout_once(target_api):
    # First request hangs/times out, second request succeeds
    async with target_api(faults=["FAULT_TIMEOUT_ONCE"]) as client:
        # First request should time out with a short timeout
        with pytest.raises(httpx.TimeoutException):
            await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194", timeout=0.1)

        # Second request should succeed
        res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194", timeout=2.0)
        assert res.status_code == 200


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fault_timeout_always(target_api):
    async with target_api(faults=["FAULT_TIMEOUT_ALWAYS"]) as client:
        with pytest.raises(httpx.TimeoutException):
            await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194", timeout=0.1)
        with pytest.raises(httpx.TimeoutException):
            await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194", timeout=0.1)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fault_503_then_ok(target_api):
    async with target_api(faults=["FAULT_503_THEN_OK"]) as client:
        # First call -> 503
        r1 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194")
        assert r1.status_code == 503

        # Second call -> 503
        r2 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194")
        assert r2.status_code == 503

        # Third call -> 200 OK
        r3 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194")
        assert r3.status_code == 200


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fault_empty_200(target_api):
    async with target_api(faults=["FAULT_EMPTY_200"]) as client:
        res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194")
        assert res.status_code == 200
        assert res.text == "" or len(res.content) == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fault_slow(target_api):
    async with target_api(faults=["FAULT_SLOW"]) as client:
        t0 = time.time()
        res = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194")
        elapsed = time.time() - t0
        assert res.status_code == 200
        assert elapsed >= 0.2  # Noticeably delayed (target_api uses configured/scaled slow delay, e.g. 2s or fast for tests)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fault_via_header(target_api):
    # Using X-Fault header per-request
    async with target_api(faults=[]) as client:
        # Regular request
        r1 = await client.get("/v1/restaurants/nearby?lat=37.7749&lng=-122.4194")
        assert r1.status_code == 200

        # Request with X-Fault: FAULT_EMPTY_200
        r2 = await client.get(
            "/v1/restaurants/nearby?lat=37.7749&lng=-122.4194",
            headers={"X-Fault": "FAULT_EMPTY_200"}
        )
        assert r2.status_code == 200
        assert r2.text == "" or len(r2.content) == 0
