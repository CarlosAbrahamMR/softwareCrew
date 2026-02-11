"""Deterministic local demo for personal-use codecrew flows."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from .config import settings
from .git_utils import git_output
from .nodes import Nodes
from .providers import ProviderError
from .state import CodecrewState, FileChange, Patch, Review, Task, TestResult
from .storage import Database, TaskMemory


def create_demo_run() -> tuple[CodecrewState, int | None]:
    cfg = settings()
    workspace = _prepare_demo_workspace(cfg.data_dir / "demo_workspace")
    db = Database(cfg.db_path)
    memory = TaskMemory(cfg.memory_path)
    provider = _DemoProvider()
    nodes = Nodes(provider=provider, db=db, memory=memory)
    task = _demo_task()
    patch = _demo_patch(task, workspace)
    run_id = "demo-" + uuid.uuid4().hex[:6]

    final = nodes.persist(
        {
            "run_id": run_id,
            "tasks": [task],
            "triaged": [
                {
                    "task": task,
                    "kind": "bug",
                    "priority": "high",
                    "reason": "demo issue with a deterministic patch",
                }
            ],
            "patches": [patch],
        }
    )
    latest = db.find_patch(run_id)
    patch_id = int(latest["id"]) if latest is not None else None
    return final, patch_id


class _DemoProvider:
    name = "demo"

    def list_open_tasks(self, limit: int = 25) -> list[Task]:
        return [_demo_task()]

    def fetch_task(self, task_id: str) -> Task:
        if task_id != "demo-1":
            raise ProviderError(f"demo task not found: {task_id}")
        return _demo_task()

    def comment_on_task(self, task_id: str, body: str) -> str:
        return f"demo-comment://{task_id}/{len(body)}"

    def commit_to_branch(self, branch: str, message: str, changes: list[FileChange]) -> str:
        return f"demo-sha-{len(branch)}-{len(message)}-{len(changes)}"

    def open_pull_request(self, branch: str, title: str, body: str, task_id: str) -> str:
        return f"demo-pr://{branch}/{task_id}/{len(title)}-{len(body)}"


def _prepare_demo_workspace(path: Path) -> Path:
    if path.exists():
        shutil.rmtree(path)
    (path / "src").mkdir(parents=True)
    (path / "tests").mkdir()
    (path / "src" / "date_utils.py").write_text(
        "from datetime import datetime\n\n\n"
        "def parse_event_date(value: str) -> datetime:\n"
        "    return datetime.fromisoformat(value)\n",
        encoding="utf-8",
    )
    (path / "tests" / "test_date_utils.py").write_text(
        "from src.date_utils import parse_event_date\n\n\n"
        "def test_parse_event_date_defaults_naive_values_to_utc():\n"
        "    parsed = parse_event_date('2026-02-11T09:00:00')\n"
        "    assert parsed.tzinfo is not None\n",
        encoding="utf-8",
    )
    git_output(path, "init")
    git_output(path, "config", "user.email", "demo@example.com")
    git_output(path, "config", "user.name", "codecrew demo")
    git_output(path, "add", ".")
    git_output(path, "commit", "-m", "demo fixture")
    return path


def _demo_task() -> Task:
    return Task(
        id="demo-1",
        number=1,
        title="Date parser keeps naive datetimes timezone-free",
        body=(
            "parse_event_date('2026-02-11T09:00:00') should default naive "
            "timestamps to UTC so comparisons against aware timestamps do not crash."
        ),
        labels=["bug", "demo"],
        author="you",
        url="demo://issues/1",
    )


def _demo_patch(task: Task, workspace: Path) -> Patch:
    before = (workspace / "src" / "date_utils.py").read_text(encoding="utf-8")
    after = (
        "from datetime import UTC, datetime\n\n\n"
        "def parse_event_date(value: str) -> datetime:\n"
        "    parsed = datetime.fromisoformat(value)\n"
        "    if parsed.tzinfo is None:\n"
        "        return parsed.replace(tzinfo=UTC)\n"
        "    return parsed\n"
    )
    return Patch(
        task_id=task["id"],
        branch="codecrew/bug/demo-1",
        title=f"bug: {task['title']}",
        body="Demo patch: default naive ISO datetimes to UTC.",
        changes=[FileChange(path="src/date_utils.py", before=before, after=after)],
        test_run=TestResult(
            command="pytest -q",
            exit_code=0,
            duration_seconds=0.1,
            output_tail="1 passed",
        ),
        review=Review(
            verdict="approve",
            summary="The demo patch is small, tested, and safe for a personal repo dry-run.",
            blocking_concerns=[],
        ),
        action="dry_run",
        provider_ref="",
        workspace_path=str(workspace),
        used_worktree=False,
    )
