"""Start a run on a running agent server, follow it live and print the report."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", default="http://localhost:8000", help="URL of the agent server")
    parser.add_argument("--target", default="http://localhost:9000", help="URL of the API to test")
    parser.add_argument("--spec", default="target_api/openapi.yaml", help="OpenAPI file that describes the API")
    parser.add_argument("--token", help="Bearer token for endpoints that need one")
    args = parser.parse_args()

    config = {"auth_token": args.token} if args.token else {}
    with httpx.Client(base_url=args.agent, timeout=None) as client:
        response = client.post("/runs", json={
            "spec": Path(args.spec).read_text(encoding="utf-8"), "base_url": args.target, "config": config,
        })
        response.raise_for_status()
        run_id = response.json()["run_id"]
        print(f"Started {run_id}")
        with client.stream("GET", f"/runs/{run_id}/events") as events:
            for line in events.iter_lines():
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    print(f"{event['node']:18} {event['decision']:20} {event['reason']}", flush=True)
        print("\n" + client.get(f"/runs/{run_id}/report").raise_for_status().text)


if __name__ == "__main__":
    main()
