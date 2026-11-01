from __future__ import annotations
import os
import re
from pathlib import Path
from typing import Dict, List
from app.agent.state import Expectation
from app.spec.parser import Endpoint


def scan_source_code(source_dir: str) -> List[Endpoint]:
    src_path = Path(source_dir)
    endpoints: List[Endpoint] = []
    if not src_path.exists():
        return endpoints

    # Regular expressions for Gin and FastAPI/Flask
    gin_group_re = re.compile(r'(\w+)\s*:=\s*(\w+)\.Group\(["\']([^"\']+)["\']\)')
    gin_route_re = re.compile(r'(\w+)\.(GET|POST|PUT|PATCH|DELETE)\(["\']([^"\']+)["\'],')
    py_route_re = re.compile(r'@(?:app|router)\.(get|post|put|patch|delete)\(["\']([^"\']+)["\']')

    for root, _, files in os.walk(src_path):
        for file in files:
            file_path = Path(root) / file
            rel_file = file_path.relative_to(src_path)

            if file.endswith(".go"):
                content = file_path.read_text(encoding="utf-8", errors="ignore")
                lines = content.splitlines()

                # Track group prefixes
                groups: Dict[str, str] = {}
                for line in lines:
                    g_match = gin_group_re.search(line)
                    if g_match:
                        group_var, parent_var, prefix = g_match.groups()
                        parent_prefix = groups.get(parent_var, "")
                        groups[group_var] = parent_prefix + prefix

                for line_idx, line in enumerate(lines, start=1):
                    r_match = gin_route_re.search(line)
                    if r_match:
                        router_var, method, sub_path = r_match.groups()
                        base = groups.get(router_var, "")
                        full_path = (base + sub_path).replace("//", "/")
                        # Normalize Gin path params :id to {id}
                        full_path = re.sub(r':([a-zA-Z_][a-zA-Z0-9_]*)', r'{\1}', full_path)

                        exp_source_ref = f"source#{rel_file}:{line_idx}"
                        exp = Expectation(
                            status_codes=[200],
                            basis="inferred_source",
                            source_ref=exp_source_ref,
                        )

                        endpoints.append(Endpoint(
                            path=full_path,
                            method=method.upper(),
                            expectations={200: exp},
                        ))

            elif file.endswith(".py"):
                content = file_path.read_text(encoding="utf-8", errors="ignore")
                lines = content.splitlines()
                for line_idx, line in enumerate(lines, start=1):
                    p_match = py_route_re.search(line)
                    if p_match:
                        method, route_path = p_match.groups()
                        exp_source_ref = f"source#{rel_file}:{line_idx}"
                        exp = Expectation(
                            status_codes=[200],
                            basis="inferred_source",
                            source_ref=exp_source_ref,
                        )
                        endpoints.append(Endpoint(
                            path=route_path,
                            method=method.upper(),
                            expectations={200: exp},
                        ))

    return endpoints
