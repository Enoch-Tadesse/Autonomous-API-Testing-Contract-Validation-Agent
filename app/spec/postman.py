from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Union
from urllib.parse import parse_qsl, urlsplit
from app.agent.state import Expectation, TestCase


def parse_postman_collection(collection_input: Union[str, Dict[str, Any]]) -> List[TestCase]:
    if isinstance(collection_input, str):
        path = Path(collection_input)
        if path.exists():
            content = path.read_text(encoding="utf-8")
        else:
            content = collection_input
        data = json.loads(content)
    else:
        data = collection_input

    items = data.get("item", [])
    cases: List[TestCase] = []

    def _process_item(item: Dict[str, Any]):
        if "item" in item:
            for sub_item in item["item"]:
                _process_item(sub_item)
            return

        req = item.get("request")
        if not req:
            return

        method = req.get("method", "GET").upper()
        url_obj = req.get("url", {})
        if isinstance(url_obj, str):
            # Parse simple URL string
            parsed = urlsplit(re.sub(r"^\{\{[^}]+\}\}", "", url_obj))
            path_str = parsed.path or "/"
            query_dict = dict(parse_qsl(parsed.query, keep_blank_values=True))
        else:
            path_segments = url_obj.get("path", [])
            path_str = "/" + "/".join(path_segments)
            query_list = url_obj.get("query", [])
            query_dict = {q.get("key"): q.get("value") for q in query_list if q.get("key")}

        headers_list = req.get("header", [])
        headers_dict = {h.get("key"): h.get("value") for h in headers_list if h.get("key")}

        body = None
        if "body" in req:
            body_mode = req["body"].get("mode")
            if body_mode == "raw":
                try:
                    body = json.loads(req["body"].get("raw", "{}"))
                except Exception:
                    body = req["body"].get("raw")

        item_name = item.get("name", "seed_request").replace(" ", "_")
        exp = Expectation(
            status_codes=[200],
            basis="documented",
            source_ref=f"postman#{item_name}",
        )

        cases.append(TestCase(
            method=method,
            path=path_str,
            query=query_dict,
            headers=headers_dict,
            body=body,
            expectation=exp,
        ))

    for top_item in items:
        _process_item(top_item)

    return cases
