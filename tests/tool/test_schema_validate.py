import pytest
from app.tools.schema_validate import execute_schema_validate, SchemaValidateArgs
from app.spec.docs_ingest import ingest_document_chunks


@pytest.mark.tool
def test_schema_validate_success():
    schema = {
        "type": "object",
        "required": ["status"],
        "properties": {"status": {"type": "string"}}
    }
    args = SchemaValidateArgs(
        instance={"status": "ok"},
        schema=schema,
    )
    result = execute_schema_validate(args)

    assert result.status == "ok"
    assert result.valid is True
    assert len(result.errors) == 0


@pytest.mark.tool
def test_schema_validate_reports_failing_paths():
    schema = {
        "type": "object",
        "required": ["items"],
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["id", "distance"],
                    "properties": {
                        "id": {"type": "string"},
                        "distance": {"type": "number"}
                    }
                }
            }
        }
    }
    # distance is a string instead of number
    instance = {
        "items": [
            {"id": "rest_001", "distance": "invalid_str_distance"}
        ]
    }
    args = SchemaValidateArgs(instance=instance, schema=schema)
    result = execute_schema_validate(args)

    assert result.status == "ok"  # Tool itself executed ok
    assert result.valid is False  # Schema validation failed
    assert len(result.errors) > 0
    # Exact JSON path reported: items -> 0 -> distance
    assert any("distance" in err for err in result.errors)


@pytest.mark.tool
def test_docs_ingest_markdown(tmp_path):
    md_file = tmp_path / "guide.md"
    md_file.write_text("# API Guide\n\nRadius maximum is 50000 meters.\n\n## Authentication\nUse Bearer token.")

    chunks = ingest_document_chunks(str(md_file))
    assert len(chunks) >= 1
    assert any("Radius" in c["text"] for c in chunks)


@pytest.mark.tool
def test_schema_validate_invalid_schema():
    args = SchemaValidateArgs(
        instance={"foo": "bar"},
        schema={"type": 999999},  # invalid type value in JSON schema
    )
    result = execute_schema_validate(args)
    assert result.status == "tool_error"
    assert "Schema validation execution error" in result.error

