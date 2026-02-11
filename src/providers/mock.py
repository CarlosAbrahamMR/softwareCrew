"""Fixture-backed provider used by the test suite.

Reads fixtures/tasks.json. Comments, branch pushes, and PR openings are
written to JSONL logs under data/ instead of hitting any remote service.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

from ..config import settings
from ..state import FileChange, Task
from .base import ProviderError, TaskProvider


class MockProvider(TaskProvider):
    name = "mock"

    def __init__(self, fixtures_dir: Path) -> None:
        self._tasks_path = fixtures_dir / "tasks.json"
        if not self._tasks_path.exists():
            raise ProviderError(f"missing fixture: {self._tasks_path}")
        data_dir = settings().data_dir
        self._comments_path = data_dir / "comments.jsonl"
        self._branches_path = data_dir / "branches.jsonl"
        self._prs_path = data_dir / "pull_requests.jsonl"

    def list_open_tasks(self, limit: int = 25) -> list[Task]:
        raw: list[dict[str, Any]] = json.loads(self._tasks_path.read_text(encoding="utf-8"))
        return [cast(Task, t) for t in raw[:limit]]

    def fetch_task(self, task_id: str) -> Task:
        for task in self.list_open_tasks(limit=1_000):
            if task["id"] == task_id:
                return task
        raise ProviderError(f"task {task_id} not found in fixtures")

    def comment_on_task(self, task_id: str, body: str) -> str:
        return self._append(self._comments_path, {"task_id": task_id, "body": body})

    def commit_to_branch(self, branch: str, message: str, changes: list[FileChange]) -> str:
        sha = f"mock-{datetime.now(timezone.utc).timestamp():.0f}"
        self._append(
            self._branches_path,
            {
                "branch": branch,
                "message": message,
                "sha": sha,
                "files": [c["path"] for c in changes],
            },
        )
        return sha

    def open_pull_request(self, branch: str, title: str, body: str, task_id: str) -> str:
        url = f"mock-pr://{branch}"
        self._append(
            self._prs_path,
            {
                "branch": branch,
                "title": title,
                "body": body,
                "task_id": task_id,
                "url": url,
            },
        )
        return url

    def _append(self, path: Path, payload: dict) -> str:
        record = {"created_at": datetime.now(timezone.utc).isoformat(), **payload}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return f"mock://{path.name}"
