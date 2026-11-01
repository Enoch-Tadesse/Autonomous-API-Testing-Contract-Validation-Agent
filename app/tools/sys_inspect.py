from __future__ import annotations
import os
import subprocess
from pathlib import Path
from typing import List, Optional, Any
from pydantic import BaseModel, Field, model_validator

ALLOWLISTED_COMMANDS = {"ls", "cat", "head", "tail", "grep", "wc", "docker"}
FORBIDDEN_SHELL_CHARS = {";", "&", "|", ">", "<", "$", "`", "\n", "(", ")"}


class SysInspectArgs(BaseModel):
    command: str
    args: List[str] = Field(default_factory=list)
    workspace_dir: str = "workspace"
    timeout_s: float = 5.0

    @model_validator(mode="before")
    def _coerce_list_command(cls, values: Any) -> Any:
        if isinstance(values, dict):
            cmd = values.get("command")
            if isinstance(cmd, list):
                if cmd:
                    values["command"] = cmd[0]
                    if not values.get("args") and len(cmd) > 1:
                        values["args"] = cmd[1:]
                else:
                    values["command"] = ""
        return values


class SysInspectResult(BaseModel):
    status: str  # ok, blocked, nonzero_exit, timeout, tool_error
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    error: Optional[str] = None


def _is_path_safe(arg: str, ws_path: Path) -> bool:
    # If argument looks like a path or flag
    if arg.startswith("-"):
        return True
    try:
        resolved = (ws_path / arg).resolve()
        return ws_path == resolved or ws_path in resolved.parents
    except Exception:
        return False


def execute_sys_inspect(args: SysInspectArgs) -> SysInspectResult:
    cmd = args.command.strip().lower()
    ws_path = Path(args.workspace_dir).resolve()

    # 1. Command allowlist check
    if cmd not in ALLOWLISTED_COMMANDS:
        return SysInspectResult(
            status="blocked",
            exit_code=1,
            error=f"Command '{args.command}' is not in allowlist: {sorted(ALLOWLISTED_COMMANDS)}",
        )

    # 2. Check for shell metacharacters in command or args
    all_tokens = [cmd] + args.args
    for token in all_tokens:
        if any(char in token for char in FORBIDDEN_SHELL_CHARS):
            return SysInspectResult(
                status="blocked",
                exit_code=1,
                error=f"Shell metacharacters forbidden in sys_inspect arguments: {token}",
            )

    # 3. Path traversal check for workspace
    for arg in args.args:
        if not _is_path_safe(arg, ws_path):
            return SysInspectResult(
                status="blocked",
                exit_code=1,
                error=f"Argument path '{arg}' resolves outside workspace '{args.workspace_dir}'",
            )

    # 4. Special check for docker
    if cmd == "docker":
        joined_args = " ".join(args.args)
        if not (joined_args.startswith("ps") or joined_args.startswith("logs --tail")):
            return SysInspectResult(
                status="blocked",
                exit_code=1,
                error="Only 'docker ps' and 'docker logs --tail' are allowed for docker",
            )

    # Execute without a shell
    try:
        full_cmd = [cmd] + args.args
        proc = subprocess.run(
            full_cmd,
            cwd=str(ws_path),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=args.timeout_s,
            shell=False,
        )

        stdout = proc.stdout
        # Truncate stdout to 8 KB
        if len(stdout) > 8192:
            stdout = stdout[:8192] + "... [TRUNCATED]"

        if proc.returncode == 0:
            return SysInspectResult(
                status="ok",
                stdout=stdout,
                stderr=proc.stderr,
                exit_code=0,
            )
        else:
            return SysInspectResult(
                status="nonzero_exit",
                stdout=stdout,
                stderr=proc.stderr,
                exit_code=proc.returncode,
                error=f"Command exited with code {proc.returncode}: {proc.stderr.strip()}",
            )

    except subprocess.TimeoutExpired:
        return SysInspectResult(
            status="timeout",
            exit_code=-1,
            error=f"Command timed out after {args.timeout_s}s",
        )
    except Exception as e:
        return SysInspectResult(
            status="tool_error",
            exit_code=-1,
            error=f"sys_inspect execution failed: {str(e)}",
        )
