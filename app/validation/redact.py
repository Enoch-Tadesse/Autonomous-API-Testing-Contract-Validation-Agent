from __future__ import annotations
import re
from pydantic import BaseModel
from typing import Any, Dict, List

# Sensitive field and header names (case-insensitive substring/equality comparison)
SENSITIVE_KEYS = {
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "password",
    "token",
    "secret",
    "api_key",
    "access_token",
    "refresh_token",
    "auth_token",
}

# Regex patterns for string redaction
JWT_PATTERN = re.compile(r'eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+')
BEARER_PATTERN = re.compile(r'Bearer\s+[A-Za-z0-9-_.]+', re.IGNORECASE)
EMAIL_PATTERN = re.compile(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+')
PHONE_PATTERN = re.compile(r'(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}')
TOKEN_PATTERN = re.compile(r'(?i)\b(?:token|tok|secret|api[_-]?key)[_-][A-Za-z0-9_-]+\b')

HEADER_PATTERN = re.compile(r'(?i)key|token|auth|secret|cookie|session|password|signature|credential')


def redact_string(text: str) -> str:
    if not isinstance(text, str):
        return text

    # Apply redactions
    text = JWT_PATTERN.sub('[REDACTED_JWT]', text)
    text = BEARER_PATTERN.sub('Bearer [REDACTED_TOKEN]', text)
    text = EMAIL_PATTERN.sub('[REDACTED_EMAIL]', text)
    text = PHONE_PATTERN.sub('[REDACTED_PHONE]', text)
    text = TOKEN_PATTERN.sub('[REDACTED_TOKEN]', text)
    return text


def redact_data(data: Any) -> Any:
    if isinstance(data, BaseModel):
        return redact_data(data.model_dump())

    if isinstance(data, dict):
        redacted_dict: Dict[str, Any] = {}
        for key, value in data.items():
            key_lower = str(key).lower()
            if key_lower == "headers" and isinstance(value, dict):  # an API can take its key in any header
                redacted_dict[key] = {
                    name: "[REDACTED_SECRET]" if HEADER_PATTERN.search(str(name)) else redact_data({name: content})[name]
                    for name, content in value.items()
                }
                continue
            if key_lower in SENSITIVE_KEYS or any(s in key_lower for s in ("token", "secret", "password", "auth", "cookie", "api_key", "x-api")):
                redacted_dict[key] = "[REDACTED_SECRET]"
            else:
                redacted_dict[key] = redact_data(value)
        return redacted_dict

    elif isinstance(data, (list, tuple, set)):
        return [redact_data(item) for item in data]

    elif isinstance(data, str):
        return redact_string(data)

    return data
