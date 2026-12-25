"""The defects that can be switched on in the target API, and the finding that proves each one was found."""
from __future__ import annotations
import re
from typing import Any, Dict, Iterable, List, NamedTuple, Optional


class Bug(NamedTuple):
    title: str
    contract: str                 # what the OpenAPI document promises
    classification: str
    endpoint: str
    parameter: Optional[str] = None


BUGS: Dict[str, Bug] = {
    "BUG_RADIUS_MIN": Bug(
        "Accept a search radius of 0", "The radius must be at least 1 metre.",
        "contract_violation", "/v1/restaurants/nearby", "radius",
    ),
    "BUG_LAT_RANGE": Bug(
        "Accept a latitude of 91", "Latitude stops at 90.",
        "contract_violation", "/v1/restaurants/nearby", "lat",
    ),
    "BUG_DISTANCE_STRING": Bug(
        "Send distances as text", "Distance is a number.",
        "schema_mismatch", "/v1/restaurants/nearby",
    ),
    "BUG_MISSING_LNG_500": Bug(
        "Crash when longitude is missing", "A missing longitude gets a 400 error.",
        "server_error", "/v1/restaurants/nearby",
    ),
    "BUG_PAGE_DUP": Bug(
        "Repeat a restaurant on page 2", "Pages list different restaurants.",
        "pagination_defect", "/v1/restaurants/nearby",
    ),
    "BUG_AUTH_BYPASS": Bug(
        "Show favorites without a login", "Favorites need a token.",
        "auth_defect", "/v1/favorites",
    ),
}


def match_finding(finding: Any, bug_ids: Iterable[str]) -> Optional[str]:
    """Return the seeded bug that a finding describes, or None if it describes none of them."""
    for bug_id in bug_ids:
        bug = BUGS[bug_id]
        if (finding.classification, finding.endpoint) == (bug.classification, bug.endpoint) and (
            bug.parameter is None or finding.parameter == bug.parameter
        ):
            return bug_id
    return None


def kitchen_for(bug_ids: Iterable[str]) -> str:
    """Name the version of the API with these bugs. The name goes into prompts, so it must not describe them."""
    return f"kitchen-{sum(1 << index for index, bug_id in enumerate(BUGS) if bug_id in bug_ids)}"


def bugs_in_kitchen(name: str) -> Optional[List[str]]:
    """Reverse kitchen_for. None means that there is no such version."""
    match = re.fullmatch(r"kitchen-([0-9]{1,3})", name)
    if not match or int(match[1]) >= 1 << len(BUGS):
        return None
    return [bug_id for index, bug_id in enumerate(BUGS) if int(match[1]) >> index & 1]
