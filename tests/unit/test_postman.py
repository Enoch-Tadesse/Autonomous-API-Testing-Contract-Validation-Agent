import pytest
from app.spec.postman import parse_postman_collection


SAMPLE_POSTMAN_COLLECTION = {
    "info": {
        "name": "Restaurant Discovery Tests",
        "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
    },
    "item": [
        {
            "name": "Get Nearby Restaurants Seed",
            "request": {
                "method": "GET",
                "url": {
                    "raw": "http://localhost:9000/v1/restaurants/nearby?lat=37.77&lng=-122.41&radius=3000",
                    "path": ["v1", "restaurants", "nearby"],
                    "query": [
                        {"key": "lat", "value": "37.77"},
                        {"key": "lng", "value": "-122.41"},
                        {"key": "radius", "value": "3000"}
                    ]
                }
            }
        },
        {
            "name": "Get Favorite Restaurant Seed",
            "request": {
                "method": "GET",
                "header": [
                    {"key": "Authorization", "value": "Bearer postman_token"}
                ],
                "url": {
                    "raw": "http://localhost:9000/v1/favorites",
                    "path": ["v1", "favorites"]
                }
            }
        }
    ]
}


@pytest.mark.unit
def test_parse_postman_collection():
    seed_cases = parse_postman_collection(SAMPLE_POSTMAN_COLLECTION)
    assert len(seed_cases) == 2

    c1 = seed_cases[0]
    assert c1.method == "GET"
    assert c1.path == "/v1/restaurants/nearby"
    assert c1.query == {"lat": "37.77", "lng": "-122.41", "radius": "3000"}
    assert c1.expectation.basis == "documented"
    assert "postman" in c1.expectation.source_ref

    c2 = seed_cases[1]
    assert c2.method == "GET"
    assert c2.path == "/v1/favorites"
    assert c2.headers.get("Authorization") == "Bearer postman_token"


@pytest.mark.unit
def test_parse_postman_from_file_and_nested(tmp_path):
    import json
    nested_collection = {
        "item": [
            {
                "name": "Folder 1",
                "item": [
                    {
                        "name": "Add Favorite",
                        "request": {
                            "method": "POST",
                            "url": "http://localhost:9000/v1/favorites",
                            "body": {
                                "mode": "raw",
                                "raw": json.dumps({"restaurant_id": "rest_001"})
                            }
                        }
                    }
                ]
            }
        ]
    }
    f_path = tmp_path / "collection.json"
    f_path.write_text(json.dumps(nested_collection))

    cases = parse_postman_collection(str(f_path))
    assert len(cases) == 1
    assert cases[0].method == "POST"
    assert cases[0].path == "http://localhost:9000/v1/favorites"
    assert cases[0].body == {"restaurant_id": "rest_001"}

