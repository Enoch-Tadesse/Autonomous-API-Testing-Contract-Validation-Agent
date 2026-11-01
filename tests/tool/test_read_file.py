import os
import pytest
from pathlib import Path
from app.tools.read_file import execute_read_file, ReadFileArgs


@pytest.fixture
def workspace_dir(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "doc.md").write_text("API documentation content")
    # Outside file
    outside = tmp_path / "secret.txt"
    outside.write_text("SECRET")
    # Symlink inside pointing outside
    try:
        os.symlink(str(outside), str(ws / "symlink_secret"))
    except Exception:
        pass
    return str(ws)


@pytest.mark.tool
def test_read_file_success(workspace_dir):
    args = ReadFileArgs(file_path="doc.md", workspace_dir=workspace_dir)
    result = execute_read_file(args)

    assert result.status == "ok"
    assert result.content == "API documentation content"


@pytest.mark.tool
def test_read_file_rejects_traversal(workspace_dir):
    args = ReadFileArgs(file_path="../../secret.txt", workspace_dir=workspace_dir)
    result = execute_read_file(args)

    assert result.status == "blocked"
    assert "traversal" in (result.error or "").lower() or "outside" in (result.error or "").lower()


@pytest.mark.tool
def test_read_file_rejects_symlink_escape(workspace_dir):
    symlink_path = Path(workspace_dir) / "symlink_secret"
    if not symlink_path.exists():
        pytest.skip("Symlinks not supported on filesystem")

    args = ReadFileArgs(file_path="symlink_secret", workspace_dir=workspace_dir)
    result = execute_read_file(args)

    assert result.status == "blocked"


@pytest.mark.tool
def test_read_file_not_found(workspace_dir):
    args = ReadFileArgs(file_path="nonexistent.txt", workspace_dir=workspace_dir)
    result = execute_read_file(args)

    assert result.status == "tool_error"
    assert "File not found" in result.error


@pytest.mark.tool
def test_read_file_is_directory(workspace_dir):
    sub = Path(workspace_dir) / "subdir"
    sub.mkdir()
    args = ReadFileArgs(file_path="subdir", workspace_dir=workspace_dir)
    result = execute_read_file(args)

    assert result.status == "tool_error"
    assert "not a regular file" in result.error


@pytest.mark.tool
def test_read_file_truncation(workspace_dir):
    large_file = Path(workspace_dir) / "large.txt"
    large_file.write_text("A" * 200)
    args = ReadFileArgs(file_path="large.txt", workspace_dir=workspace_dir, max_bytes=50)
    result = execute_read_file(args)

    assert result.status == "ok"
    assert len(result.content) < 100
    assert "[TRUNCATED]" in result.content

