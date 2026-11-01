from __future__ import annotations
from typing import Any, Dict, List, Optional
import jsonschema
from pydantic import BaseModel, Field


class SchemaValidateArgs(BaseModel):
    instance: Any
    schema: Dict[str, Any]


class SchemaValidateResult(BaseModel):
    status: str = "ok"
    valid: bool
    errors: List[str] = Field(default_factory=list)
    error: Optional[str] = None


def execute_schema_validate(args: SchemaValidateArgs) -> SchemaValidateResult:
    try:
        validator = jsonschema.Draft202012Validator(args.schema)
        errors = list(validator.iter_errors(args.instance))

        if not errors:
            return SchemaValidateResult(
                status="ok",
                valid=True,
                errors=[],
            )

        formatted_errors = []
        for e in errors[:10]:
            path_str = " -> ".join(str(p) for p in e.path) or "(root)"
            formatted_errors.append(f"Property '{path_str}': {e.message}")

        return SchemaValidateResult(
            status="ok",
            valid=False,
            errors=formatted_errors,
        )

    except Exception as e:
        return SchemaValidateResult(
            status="tool_error",
            valid=False,
            error=f"Schema validation execution error: {str(e)}",
        )
