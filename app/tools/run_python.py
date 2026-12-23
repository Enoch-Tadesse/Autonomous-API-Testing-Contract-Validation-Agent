from __future__ import annotations
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional
from pydantic import BaseModel


class RunPythonArgs(BaseModel):
    code: str
    timeout_s: float = 5.0


class RunPythonResult(BaseModel):
    status: str  # ok, nonzero_exit, timeout, tool_error, blocked
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    error: Optional[str] = None


SANDBOX_PRELUDE = """
import sys
import os

# Sandbox security guards: block network socket creation
try:
    import socket
    def _blocked_connect(*args, **kwargs):
        raise PermissionError("Network socket connection blocked by sandbox")
    socket.socket.connect = _blocked_connect
except Exception:
    pass

# Block reads of sensitive system files outside sandbox
_orig_open = open
def _sandbox_open(file, *args, **kwargs):
    try:
        f_path = os.path.abspath(str(file))
        if f_path.startswith('/etc') or f_path.startswith('/root') or f_path.startswith('/home'):
            # Allow only tempdir or python standard library
            cwd = os.getcwd()
            if not f_path.startswith(cwd) and not f_path.startswith('/usr/lib') and not f_path.startswith('/usr/local'):
                raise PermissionError(f"Access to path outside sandbox blocked: {file}")
    except Exception as e:
        if isinstance(e, PermissionError):
            raise
    return _orig_open(file, *args, **kwargs)
import builtins
builtins.open = _sandbox_open
"""


def _set_resource_limits():
    try:
        # 256 MB address space limit
        limit_bytes = 256 * 1024 * 1024
        _, hard_as = resource.getrlimit(resource.RLIMIT_AS)
        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, hard_as))
        # Fork bomb limit (max 50 processes for child)
        _, hard_nproc = resource.getrlimit(resource.RLIMIT_NPROC)
        resource.setrlimit(resource.RLIMIT_NPROC, (50, hard_nproc))
    except Exception:
        pass



def execute_run_python(args: RunPythonArgs) -> RunPythonResult:
    with tempfile.TemporaryDirectory() as temp_dir:
        script_file = Path(temp_dir) / "sandbox_script.py"
        full_code = SANDBOX_PRELUDE + "\n" + args.code
        script_file.write_text(full_code, encoding="utf-8")

        try:
            proc = subprocess.Popen(
                [sys.executable, "-I", str(script_file)],
                cwd=temp_dir,
                env={"PATH": "/usr/bin:/bin"},  # keep API keys away from generated code
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                preexec_fn=_set_resource_limits,
            )

            try:
                stdout, stderr = proc.communicate(timeout=args.timeout_s)
                exit_code = proc.returncode

                # Truncate stdout to 8 KB
                max_bytes = 8192
                if len(stdout) > max_bytes:
                    stdout = stdout[:max_bytes] + "... [TRUNCATED]"

                if exit_code == 0:
                    return RunPythonResult(
                        status="ok",
                        stdout=stdout,
                        stderr=stderr,
                        exit_code=0,
                    )
                else:
                    return RunPythonResult(
                        status="nonzero_exit",
                        stdout=stdout,
                        stderr=stderr,
                        exit_code=exit_code,
                        error=f"Process exited with code {exit_code}: {stderr.strip()}",
                    )

            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return RunPythonResult(
                    status="timeout",
                    exit_code=-1,
                    error=f"Python execution timeout: timed out after {args.timeout_s}s",
                )

        except Exception as e:
            return RunPythonResult(
                status="tool_error",
                exit_code=-1,
                error=f"Failed to execute Python subprocess: {str(e)}",
            )
