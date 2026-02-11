import subprocess
from pathlib import Path

import pytest

from src import config
from src.config import settings
from src.crew import workspace as ws
from src.crew.workspace import WorkingPatch


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    monkeypatch.setenv("WORKSPACE_DIR", str(ws_dir))
    config.reset_settings()
    return ws_dir


def test_write_stages_and_persists(workspace: Path) -> None:
    patch = WorkingPatch(task_id="42", workspace=workspace)
    msg = ws.write_file(patch, path="hello.txt", content="hi")
    assert "wrote hello.txt" in msg
    assert (workspace / "hello.txt").read_text() == "hi"
    assert patch.changes == {"hello.txt": "hi"}


def test_write_rejects_escape(workspace: Path) -> None:
    patch = WorkingPatch(task_id="42", workspace=workspace)
    out = ws.write_file(patch, path="../oops.txt", content="x")
    assert out.startswith("error:")
    assert not (workspace.parent / "oops.txt").exists()


def test_read_reports_missing(workspace: Path) -> None:
    assert "does not exist" in ws.read_file("ghost.py")


def test_list_and_search(workspace: Path) -> None:
    (workspace / "a.py").write_text("def hello():\n    return 42\n")
    (workspace / "b.txt").write_text("nothing matches here\n")

    listing = ws.list_files(pattern="**/*.py")
    assert "a.py" in listing
    assert "b.txt" not in listing

    hits = ws.search_code(query=r"\b42\b")
    assert "a.py:2" in hits


def test_to_file_changes_captures_before_after(workspace: Path) -> None:
    (workspace / "existing.py").write_text("old\n")
    patch = WorkingPatch(task_id="42", workspace=workspace)
    ws.write_file(patch, path="existing.py", content="new\n")

    changes = patch.to_file_changes()
    assert len(changes) == 1
    assert changes[0]["path"] == "existing.py"
    assert changes[0]["before"] == "old\n"
    assert changes[0]["after"] == "new\n"


def test_to_file_changes_preserves_original_across_multiple_writes(workspace: Path) -> None:
    (workspace / "existing.py").write_text("old\n")
    patch = WorkingPatch(task_id="42", workspace=workspace)

    ws.write_file(patch, path="existing.py", content="first\n")
    ws.write_file(patch, path="existing.py", content="second\n")

    changes = patch.to_file_changes()
    assert changes[0]["before"] == "old\n"
    assert changes[0]["after"] == "second\n"


def test_restore_returns_workspace_to_original_state(workspace: Path) -> None:
    (workspace / "existing.py").write_text("old\n")
    patch = WorkingPatch(task_id="42", workspace=workspace)

    ws.write_file(patch, path="existing.py", content="new\n")
    ws.write_file(patch, path="new.py", content="created\n")
    patch.restore()

    assert (workspace / "existing.py").read_text() == "old\n"
    assert not (workspace / "new.py").exists()


def test_run_tests_reports_missing_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "missing"))
    config.reset_settings()

    msg, result = ws.run_tests()

    assert msg.startswith("error: workspace does not exist")
    assert result["exit_code"] == -1


def test_run_tests_rejects_unsafe_extra_args(workspace: Path) -> None:
    msg, result = ws.run_tests("; rm -rf .")

    assert msg == "error: unsafe characters in extra test args"
    assert result["exit_code"] == -1


def test_task_workspace_uses_temporary_git_worktree(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("USE_WORKTREE", "true")
    config.reset_settings()
    subprocess.run(["git", "init"], cwd=workspace, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=workspace,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=workspace,
        check=True,
        capture_output=True,
        text=True,
    )
    (workspace / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=workspace, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init"],
        cwd=workspace,
        check=True,
        capture_output=True,
        text=True,
    )

    with ws.task_workspace("42") as session:
        temp_path = session.path
        assert session.used_worktree is True
        assert temp_path != workspace
        assert temp_path.exists()
        assert settings().workspace_dir == temp_path

    assert settings().workspace_dir == workspace
    assert not temp_path.exists()


def test_task_workspace_falls_back_without_git(workspace: Path) -> None:
    with ws.task_workspace("42") as session:
        assert session.used_worktree is False
        assert session.path == workspace
