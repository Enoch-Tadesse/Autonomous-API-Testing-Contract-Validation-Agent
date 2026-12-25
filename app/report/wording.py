"""Say in plain words what a finding means, for people who don't know the agent's internal terms."""
from __future__ import annotations
import ast
import re
from typing import Any, List, NamedTuple, Optional, Tuple

TYPE_NAMES = {
    "number": "a number", "integer": "a whole number", "string": "text", "boolean": "true or false",
    "array": "a list", "object": "an object", "null": "empty",
}


class Explanation(NamedTuple):
    title: str
    expected: str
    actual: str


def _capital(text: str) -> str:
    """Start a sentence. Parameter names keep their spelling."""
    return text if "=" in text else text[:1].upper() + text[1:]


def _schema_errors(actual: str) -> List[Tuple[Optional[str], str]]:
    """Return the field and message of each schema error that the check recorded."""
    errors = []
    for path, message in re.findall(r"Path '(\[.*?\])': (.*?)(?=; Path '\[|$)", actual, re.DOTALL):
        try:
            names = [part for part in ast.literal_eval(path) if isinstance(part, str)]
        except (ValueError, SyntaxError):
            names = []
        errors.append((names[-1] if names else None, message))
    return errors


def _explain_schema(actual: str) -> Explanation:
    errors = _schema_errors(actual)
    if not errors:
        return Explanation("Answers in the wrong format", "The answer should have the format that the contract describes.", actual)
    field, message = errors[0]
    missing = re.fullmatch(r"'(.*)' is a required property", message)
    wrong_type = re.fullmatch(r"(.*) is not of type (.*)", message, re.DOTALL)
    if missing:
        field = missing[1]
        title, expected, happened = f"Leaves out {field}", f"Every answer should include {field}.", f"{field} was missing."
    elif wrong_type:
        kinds = " or ".join(TYPE_NAMES.get(kind, kind) for kind in re.findall(r"'(\w+)'", wrong_type[2]))
        value = wrong_type[1] if len(wrong_type[1]) <= 80 else f"{wrong_type[1][:80]}…"
        if value.startswith(("'", '"')):
            value = f"the text {value}"
        name = field or "The answer"
        title = f"Sends {field} in the wrong format" if field else "Answers in the wrong format"
        expected, happened = f"{name} should be {kinds}.", f"{name} was {value}."
    else:
        title = f"Sends a value for {field} that the contract doesn't allow" if field else "Answers in the wrong format"
        expected = "The answer should have the format that the contract describes."
        happened = f"{field}: {message[:200]}" if field else message[:200]
    others = sorted({name for name, _ in errors if name and name != field}) if not missing else []
    if others:
        happened += f" Other fields were wrong too: {', '.join(others)}."
    return Explanation(title, expected, happened)


def explain(finding: Any) -> Explanation:
    kind, expected, actual = finding.classification, str(finding.expected), str(finding.actual)
    if kind == "schema_mismatch":
        return _explain_schema(actual)
    if kind == "pagination_defect":
        return Explanation("Repeats items on the next page", "Each page should list different items.", "The same item appeared on two pages.")

    status = re.match(r"Status (\d{3})(?: \(sent (.*)\))?$", actual, re.DOTALL)
    allowed = re.findall(r"\b\d{3}\b", expected)
    if not status or not allowed:
        return Explanation("Disagrees with the contract", expected, actual)
    code, sent = status[1], status[2]
    missing = re.fullmatch(r"no (\S+)", sent) if sent else None
    codes = " or ".join(allowed)
    refuse = all(value.startswith("4") for value in allowed)
    accept = all(value.startswith("2") for value in allowed)
    should = (f"It should refuse this with status {codes}." if refuse else
              f"It should accept this with status {codes}." if accept else f"It should answer with status {codes}.")
    what = f"a request without {missing[1]}" if missing else sent or "the request"

    if kind == "server_error":
        when = f"when {missing[1]} is missing" if missing else f"when it gets {sent}" if sent else "instead of answering"
        return Explanation(f"Crashes {when}", should, f"It failed with status {code}.")
    if kind == "auth_defect":
        if code == "200":
            return Explanation("Lets people in without a valid token", f"It should refuse them with status {codes}.",
                               "It answered normally with status 200.")
        return Explanation("Asks for a login that the contract doesn't mention", should, f"It refused with status {code}.")
    if code.startswith("2") and refuse:
        return Explanation(f"Accepts {what}, which the contract forbids", should, f"{_capital(what)} was accepted with status {code}.")
    if code.startswith("4") and accept:
        return Explanation(f"Refuses {what}, which the contract allows", should, f"{_capital(what)} was refused with status {code}.")
    return Explanation(f"Answers {what} with the wrong status", should, f"It answered with status {code}.")
