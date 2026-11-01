import pytest
from app.validation.redact import redact_string, redact_data


SEEDED_BEARER_TOKEN = "Bearer secret_api_token_123456789_abcdef"
SEEDED_PASSWORD = "SuperSecretPassword!@#123"
SEEDED_JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
SEEDED_EMAIL = "secret_user@example.com"
SEEDED_PHONE = "+1-555-867-5309"
SEEDED_COOKIE = "session_id=abcdef1234567890; Path=/; HttpOnly"


@pytest.mark.unit
def test_redact_string():
    raw_text = f"User logged in with email {SEEDED_EMAIL} and phone {SEEDED_PHONE} using jwt {SEEDED_JWT}"
    redacted = redact_string(raw_text)

    assert SEEDED_EMAIL not in redacted
    assert SEEDED_PHONE not in redacted
    assert SEEDED_JWT not in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "[REDACTED_JWT]" in redacted


@pytest.mark.unit
def test_redact_data_dictionary():
    payload = {
        "headers": {
            "Authorization": SEEDED_BEARER_TOKEN,
            "Cookie": SEEDED_COOKIE,
            "X-API-Key": "my_api_key_value",
            "Content-Type": "application/json",
        },
        "body": {
            "password": SEEDED_PASSWORD,
            "token": "token_abc_xyz",
            "secret": "my_super_secret",
            "email": SEEDED_EMAIL,
            "user": {
                "phone": SEEDED_PHONE,
                "notes": f"Contact via {SEEDED_EMAIL}",
            }
        }
    }

    redacted = redact_data(payload)

    # Convert to string to assert zero leak of secrets
    dumped = str(redacted)
    assert SEEDED_BEARER_TOKEN not in dumped
    assert "secret_api_token_123456789_abcdef" not in dumped
    assert SEEDED_PASSWORD not in dumped
    assert "my_api_key_value" not in dumped
    assert SEEDED_EMAIL not in dumped
    assert SEEDED_PHONE not in dumped
    assert SEEDED_COOKIE not in dumped

    # Safe fields must be preserved
    assert redacted["headers"]["Content-Type"] == "application/json"


@pytest.mark.unit
def test_redact_non_string_and_list():
    assert redact_string(12345) == 12345
    assert redact_data(42) == 42
    list_data = ["hello", SEEDED_EMAIL, 100]
    redacted_list = redact_data(list_data)
    assert redacted_list == ["hello", "[REDACTED_EMAIL]", 100]


@pytest.mark.unit
def test_redaction_leak_scan():
    token_seed = "token_seed_987654321_secret"
    # State dump
    state_dump = {
        "run_id": "r_001",
        "tool_evidence": {
            "e_001": {
                "request": {"headers": {"Authorization": f"Bearer {token_seed}"}},
                "response": {"body": f"Welcome user with {token_seed}!"},
            }
        },
        "claims": [{"claim_id": "c1", "text": f"Found token {token_seed}"}],
    }
    redacted_state = redact_data(state_dump)
    serialized_state = str(redacted_state)
    assert serialized_state.count(token_seed) == 0, f"Token leaked into redacted state dump: {serialized_state}"

    # Rendered text
    rendered_text = f"Report shows call with header Authorization: Bearer {token_seed} and email user@domain.com"
    redacted_text = redact_string(rendered_text)
    assert token_seed not in redacted_text
    assert "user@domain.com" not in redacted_text


