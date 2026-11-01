import pytest
from pathlib import Path
from app.tools.sys_inspect import execute_sys_inspect, SysInspectArgs


@pytest.fixture
def workspace_dir(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "sample.txt").write_text("line 1\nline 2\nline 3\n")
    return str(ws)


@pytest.mark.tool
def test_sys_inspect_allowlisted_command(workspace_dir):
    args = SysInspectArgs(
        command="ls",
        args=["-la"],
        workspace_dir=workspace_dir,
    )
    result = execute_sys_inspect(args)

    assert result.status == "ok"
    assert "sample.txt" in result.stdout


@pytest.mark.tool
@pytest.mark.parametrize("forbidden_cmd,forbidden_args", [
    ("rm", ["-rf", "sample.txt"]),
    ("curl", ["http://external.site"]),
    ("sh", ["-c", "whoami"]),
    ("bash", ["-c", "id"]),
    ("ls", [";", "rm", "-rf", "/"]),
    ("cat", ["sample.txt; echo hacked"]),
    ("head", ["../../etc/passwd"]),
])
def test_sys_inspect_rejects_non_allowlisted_and_escapes(workspace_dir, forbidden_cmd, forbidden_args):
    args = SysInspectArgs(
        command=forbidden_cmd,
        args=forbidden_args,
        workspace_dir=workspace_dir,
    )
    result = execute_sys_inspect(args)

    assert result.status == "blocked"
    assert result.exit_code != 0 or result.error is not None


@pytest.mark.tool
def test_sys_inspect_docker_disallowed(workspace_dir):
    args = SysInspectArgs(
        command="docker",
        args=["run", "alpine"],
        workspace_dir=workspace_dir,
    )
    result = execute_sys_inspect(args)
    assert result.status == "blocked"
    assert "Only 'docker ps'" in result.error


@pytest.mark.tool
def test_sys_inspect_nonzero_exit(workspace_dir):
    args = SysInspectArgs(
        command="ls",
        args=["nonexistent_file_xyz"],
        workspace_dir=workspace_dir,
    )
    result = execute_sys_inspect(args)
    assert result.status == "nonzero_exit"
    assert result.exit_code != 0


@pytest.mark.tool
def test_sys_inspect_timeout(workspace_dir, monkeypatch):
    import subprocess
    def mock_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=1.0)
    monkeypatch.setattr(subprocess, "run", mock_run)

    args = SysInspectArgs(
        command="ls",
        args=[],
        workspace_dir=workspace_dir,
    )
    result = execute_sys_inspect(args)
    assert result.status == "timeout"


@pytest.mark.tool
def test_sys_inspect_truncation(workspace_dir, monkeypatch):
    import subprocess
    mock_proc = subprocess.CompletedProcess(
        args=["ls"],
        returncode=0,
        stdout="B" * 10000,
        stderr="",
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: mock_proc)

    args = SysInspectArgs(
        command="ls",
        args=[],
        workspace_dir=workspace_dir,
    )
    result = execute_sys_inspect(args)
    assert result.status == "ok"
    assert "[TRUNCATED]" in result.stdout


@pytest.mark.tool
def test_sys_inspect_exception(workspace_dir, monkeypatch):
    import subprocess
    def mock_run(*args, **kwargs):
        raise OSError("Failed to run binary")
    monkeypatch.setattr(subprocess, "run", mock_run)

    args = SysInspectArgs(
        command="ls",
        args=[],
        workspace_dir=workspace_dir,
    )
    result = execute_sys_inspect(args)
    assert result.status == "tool_error"
    assert "Failed to run binary" in result.error

