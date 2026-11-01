import pytest
from app.tools.run_python import execute_run_python, RunPythonArgs


@pytest.mark.tool
def test_run_python_prints_output():
    code = "import json; print(json.dumps({'lat': 37.77, 'lng': -122.41}))"
    args = RunPythonArgs(code=code)
    result = execute_run_python(args)

    assert result.status == "ok"
    assert "37.77" in result.stdout
    assert result.exit_code == 0


@pytest.mark.tool
def test_run_python_infinite_loop_timeout():
    code = "while True: pass"
    # timeout 1 second for test
    args = RunPythonArgs(code=code, timeout_s=1.0)
    result = execute_run_python(args)

    assert result.status == "timeout"
    assert "timeout" in (result.error or "").lower()


@pytest.mark.tool
def test_run_python_nonzero_exit():
    code = "import sys; sys.exit(42)"
    args = RunPythonArgs(code=code)
    result = execute_run_python(args)

    assert result.status == "nonzero_exit"
    assert result.exit_code == 42


@pytest.mark.tool
def test_run_python_sandbox_block_socket():
    # Attempt to open a network socket
    code = """
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.connect(('1.1.1.1', 80))
"""
    args = RunPythonArgs(code=code)
    result = execute_run_python(args)

    # Must fail / block
    assert result.status in ("nonzero_exit", "tool_error", "blocked")
    assert result.exit_code != 0 or result.error is not None


@pytest.mark.tool
def test_run_python_sandbox_block_read_outside():
    # Attempt to read /etc/shadow or /etc/passwd outside temp dir
    code = """
with open('/etc/shadow', 'r') as f:
    print(f.read())
"""
    args = RunPythonArgs(code=code)
    result = execute_run_python(args)

    assert result.status in ("nonzero_exit", "tool_error", "blocked")
    assert result.exit_code != 0 or result.error is not None


@pytest.mark.tool
def test_run_python_sandbox_fork_bomb():
    code = """
import os
for _ in range(100):
    try:
        os.fork()
    except Exception:
        break
"""
    args = RunPythonArgs(code=code, timeout_s=1.0)
    result = execute_run_python(args)
    # Must terminate safely without crashing host
    assert result.status in ("ok", "nonzero_exit", "timeout", "tool_error")


@pytest.mark.tool
def test_run_python_truncation():
    code = "print('A' * 10000)"
    args = RunPythonArgs(code=code)
    result = execute_run_python(args)

    assert result.status == "ok"
    assert len(result.stdout) < 9000
    assert "[TRUNCATED]" in result.stdout


@pytest.mark.tool
def test_run_python_resource_limits_direct():
    import resource
    from app.tools.run_python import _set_resource_limits
    orig_as = resource.getrlimit(resource.RLIMIT_AS)
    orig_nproc = resource.getrlimit(resource.RLIMIT_NPROC)
    try:
        _set_resource_limits()
    finally:
        resource.setrlimit(resource.RLIMIT_AS, orig_as)
        resource.setrlimit(resource.RLIMIT_NPROC, orig_nproc)



@pytest.mark.tool
def test_run_python_execution_exception(monkeypatch):
    import subprocess
    def mock_popen(*args, **kwargs):
        raise OSError("Subprocess failed to start")
    monkeypatch.setattr(subprocess, "Popen", mock_popen)

    args = RunPythonArgs(code="print('hi')")
    result = execute_run_python(args)

    assert result.status == "tool_error"
    assert "Failed to execute" in result.error

