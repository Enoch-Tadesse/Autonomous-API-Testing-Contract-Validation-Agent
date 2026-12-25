import os
import asyncio
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, Request, Response, Header, HTTPException, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel


app = FastAPI(title="Restaurant Discovery API", version="1.0.0")

# State for faults and bugs
state = {
    "bugs": set(),
    "faults": set(),
    "fault_path": None,  # when set, faults only affect paths starting with this
    "fault_503_count": 0,
    "timeout_once_fired": False,
}

SAMPLE_RESTAURANTS = [
    {
        "id": f"rest_{i:03d}",
        "name": f"Restaurant {chr(65 + i)}",
        "lat": 37.7749 + (i * 0.005),
        "lng": -122.4194 + (i * 0.005),
        "distance": round(500.0 * (i + 1), 1),
        "rating": round(3.5 + (i * 0.1) % 1.5, 1),
        "address": f"{100 * (i + 1)} Market St, San Francisco, CA",
    }
    for i in range(20)
]


def get_active_bugs(request: Request) -> set:
    bugs = set(state["bugs"])
    env_bugs = os.environ.get("SEEDED_BUGS", "")
    if env_bugs:
        bugs.update(b.strip() for b in env_bugs.split(",") if b.strip())
    # Allow request state override
    if hasattr(request.app.state, "bugs") and request.app.state.bugs:
        bugs.update(request.app.state.bugs)
    bugs.update(getattr(request.state, "bugs", ()))  # chosen for this request only
    return bugs


def get_active_faults(request: Request) -> set:
    faults = set(state["faults"])
    header_fault = request.headers.get("X-Fault")
    if header_fault:
        faults.add(header_fault.strip())
    env_faults = os.environ.get("FAULTS", "")
    if env_faults:
        faults.update(f.strip() for f in env_faults.split(",") if f.strip())
    if hasattr(request.app.state, "faults") and request.app.state.faults:
        faults.update(request.app.state.faults)
    return faults


@app.middleware("http")
async def fault_middleware(request: Request, call_next):
    if request.url.path == "/__admin/reset":
        return await call_next(request)

    active_faults = get_active_faults(request)
    if state["fault_path"] and not request.url.path.startswith(state["fault_path"]):
        active_faults = set()

    if "FAULT_TIMEOUT_ALWAYS" in active_faults:
        await asyncio.sleep(10.0)

    if "FAULT_TIMEOUT_ONCE" in active_faults:
        if not state["timeout_once_fired"]:
            state["timeout_once_fired"] = True
            await asyncio.sleep(10.0)

    if "FAULT_503_THEN_OK" in active_faults:
        if state["fault_503_count"] < 2:
            state["fault_503_count"] += 1
            return JSONResponse(status_code=503, content={"error": "service_unavailable", "message": "Service Temporarily Unavailable"})

    if "FAULT_SLOW" in active_faults:
        # Adds noticeable delay
        await asyncio.sleep(0.3)

    if "FAULT_EMPTY_200" in active_faults:
        return Response(status_code=200, content="", media_type="application/json")

    return await call_next(request)


@app.post("/__admin/reset")
async def admin_reset():
    state["fault_503_count"] = 0
    state["timeout_once_fired"] = False
    return {"status": "ok"}


@app.get("/v1/restaurants/nearby")
async def get_nearby_restaurants(
    request: Request,
    lat: Optional[str] = None,
    lng: Optional[str] = None,
    radius: Optional[str] = None,
    page: Optional[str] = "1",
    page_size: Optional[str] = "10",
):
    active_bugs = get_active_bugs(request)

    # Missing lat
    if lat is None:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "lat is required"})

    # Parse lat
    try:
        lat_f = float(lat)
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "lat must be a number"})

    # Check lat range
    if lat_f < -90.0:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "lat must be >= -90"})
    if lat_f > 90.0 and "BUG_LAT_RANGE" not in active_bugs:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "lat must be <= 90"})

    # Missing lng
    if lng is None:
        if "BUG_MISSING_LNG_500" in active_bugs:
            return JSONResponse(status_code=500, content={"error": "internal_error", "message": "Internal Server Error: nil pointer for lng"})
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "lng is required"})

    # Parse lng
    try:
        lng_f = float(lng)
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "lng must be a number"})

    if lng_f < -180.0 or lng_f > 180.0:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "lng must be between -180 and 180"})

    # Radius
    radius_val = 5000
    if radius is not None:
        try:
            radius_val = int(radius)
        except ValueError:
            return JSONResponse(status_code=400, content={"error": "bad_request", "message": "radius must be an integer"})

        if radius_val <= 0 and "BUG_RADIUS_MIN" not in active_bugs:
            return JSONResponse(status_code=400, content={"error": "bad_request", "message": "radius must be >= 1"})

        if radius_val > 50000:
            return JSONResponse(status_code=400, content={"error": "bad_request", "message": "radius must be <= 50000"})

    # Page & Page size
    try:
        page_val = int(page) if page is not None else 1
        page_size_val = int(page_size) if page_size is not None else 10
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "page and page_size must be integers"})

    if page_val < 1 or page_size_val < 1 or page_size_val > 100:
        return JSONResponse(status_code=400, content={"error": "bad_request", "message": "invalid pagination parameters"})

    # Pagination slice
    start_idx = (page_val - 1) * page_size_val
    if "BUG_PAGE_DUP" in active_bugs and page_val == 2:
        # Page 2 repeats the last item of page 1
        start_idx = max(0, page_size_val - 1)

    items = SAMPLE_RESTAURANTS[start_idx : start_idx + page_size_val]

    # Convert items
    result_items = []
    for item in items:
        item_copy = dict(item)
        if "BUG_DISTANCE_STRING" in active_bugs:
            item_copy["distance"] = str(item_copy["distance"])
        result_items.append(item_copy)

    return {
        "items": result_items,
        "page": page_val,
        "page_size": page_size_val,
        "total": len(SAMPLE_RESTAURANTS),
    }


@app.get("/v1/restaurants/{id}")
async def get_restaurant_by_id(id: str):
    for r in SAMPLE_RESTAURANTS:
        if r["id"] == id:
            return r
    return JSONResponse(status_code=404, content={"error": "not_found", "message": f"Restaurant {id} not found"})


@app.get("/v1/favorites")
async def get_favorites(request: Request, authorization: Optional[str] = Header(None)):
    active_bugs = get_active_bugs(request)
    if "BUG_AUTH_BYPASS" not in active_bugs:
        if not authorization or not authorization.startswith("Bearer "):
            return JSONResponse(status_code=401, content={"error": "unauthorized", "message": "Bearer token required"})

    return SAMPLE_RESTAURANTS[:3]


class AddFavoriteRequest(BaseModel):
    restaurant_id: str


@app.post("/v1/favorites", status_code=status.HTTP_201_CREATED)
async def add_favorite(body: AddFavoriteRequest, authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        return JSONResponse(status_code=401, content={"error": "unauthorized", "message": "Bearer token required"})

    return {"id": "fav_001", "restaurant_id": body.restaurant_id}


@app.delete("/v1/favorites/{id}")
async def delete_favorite(id: str, authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        return JSONResponse(status_code=401, content={"error": "unauthorized", "message": "Bearer token required"})

    return {"status": "removed"}
