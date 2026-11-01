from __future__ import annotations
import os
from pathlib import Path
from typing import Optional, Any
from pydantic import BaseModel


class ReadFileArgs(BaseModel):
    file_path: str = ""
    path: Optional[str] = None
    workspace_dir: str = "workspace"
    max_bytes: int = 8192

    def model_post_init(self, __context: Any) -> None:
        if not self.file_path and self.path:
            self.file_path = self.path
        elif not self.path and self.file_path:
            self.path = self.file_path


class ReadFileResult(BaseModel):
    status: str  # ok, blocked, tool_error
    content: str = ""
    error: Optional[str] = None


def execute_read_file(args: ReadFileArgs) -> ReadFileResult:
    ws_path = Path(args.workspace_dir).resolve()
    target_path = ws_path / args.file_path

    try:
        # Resolve real path to guard against symlink escape and traversal
        resolved_path = target_path.resolve()
        if not (ws_path == resolved_path or ws_path in resolved_path.parents):
            return ReadFileResult(
                status="blocked",
                error=f"Path traversal or symlink escape detected: {args.file_path} points outside workspace",
            )

        # Check if file exists
        if not resolved_path.exists():
            return ReadFileResult(
                status="tool_error",
                error=f"File not found: {args.file_path}",
            )

        # Check if it's a file
        if not resolved_path.is_file():
            return ReadFileResult(
                status="tool_error",
                error=f"Path is not a regular file: {args.file_path}",
            )

        content = resolved_path.read_text(encoding="utf-8", errors="replace")
        if len(content) > args.max_bytes:
            content = content[:args.max_bytes] + "... [TRUNCATED]"

        return ReadFileResult(
            status="ok",
            content=content,
        )

    except Exception as e:
        return ReadFileResult(
            status="tool_error",
            error=f"Failed to read file: {str(e)}",
        )
