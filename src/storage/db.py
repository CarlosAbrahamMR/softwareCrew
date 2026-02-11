"""SQLite-backed audit + dedup for processed tasks and shipped patches."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from ..state import Patch, TriagedTask

SCHEMA = """
CREATE TABLE IF NOT EXISTS processed_tasks (
    task_id      TEXT PRIMARY KEY,
    number       INTEGER NOT NULL,
    title        TEXT NOT NULL,
    kind         TEXT NOT NULL,
    priority     TEXT NOT NULL,
    reason       TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patches (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL,
    task_id         TEXT NOT NULL,
    branch          TEXT NOT NULL,
    title           TEXT NOT NULL,
    files_changed   TEXT NOT NULL,
    file_count      INTEGER NOT NULL,
    review_verdict  TEXT NOT NULL,
    review_summary  TEXT NOT NULL,
    test_exit_code  INTEGER NOT NULL,
    test_duration   REAL NOT NULL,
    action          TEXT NOT NULL,
    provider_ref    TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_patches_task   ON patches(task_id);
CREATE INDEX IF NOT EXISTS ix_patches_run    ON patches(run_id);
CREATE INDEX IF NOT EXISTS ix_patches_action ON patches(action);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)
            self._migrate(c)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---------- processed tasks ----------

    def processed_ids(self) -> set[str]:
        with self._conn() as c:
            rows = c.execute("SELECT task_id FROM processed_tasks").fetchall()
        return {r["task_id"] for r in rows}

    def mark_processed(self, triaged: list[TriagedTask]) -> None:
        if not triaged:
            return
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            (
                t["task"]["id"],
                t["task"]["number"],
                t["task"]["title"],
                t["kind"],
                t["priority"],
                t["reason"],
                now,
            )
            for t in triaged
        ]
        with self._conn() as c:
            c.executemany(
                "INSERT OR REPLACE INTO processed_tasks "
                "(task_id, number, title, kind, priority, reason, processed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )

    # ---------- patches ----------

    def _migrate(self, c: sqlite3.Connection) -> None:
        existing = {
            row["name"]
            for row in c.execute("PRAGMA table_info(patches)").fetchall()
        }
        columns = {
            "risk_level": "TEXT NOT NULL DEFAULT 'medium'",
            "risk_reasons": "TEXT NOT NULL DEFAULT '[]'",
            "artifact_path": "TEXT NOT NULL DEFAULT ''",
            "diff_path": "TEXT NOT NULL DEFAULT ''",
            "test_output_path": "TEXT NOT NULL DEFAULT ''",
            "auto_pr_allowed": "INTEGER NOT NULL DEFAULT 0",
            "workspace_path": "TEXT NOT NULL DEFAULT ''",
            "used_worktree": "INTEGER NOT NULL DEFAULT 0",
            "dispatch_note": "TEXT NOT NULL DEFAULT ''",
        }
        for name, ddl in columns.items():
            if name not in existing:
                c.execute(f"ALTER TABLE patches ADD COLUMN {name} {ddl}")

    def save_patch(self, run_id: str, patch: Patch) -> int:
        now = datetime.now(timezone.utc).isoformat()
        files_changed = [c["path"] for c in patch["changes"]]
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO patches "
                "(run_id, task_id, branch, title, files_changed, file_count, "
                " review_verdict, review_summary, test_exit_code, test_duration, "
                " action, provider_ref, risk_level, risk_reasons, artifact_path, "
                " diff_path, test_output_path, auto_pr_allowed, workspace_path, "
                " used_worktree, dispatch_note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    patch["task_id"],
                    patch["branch"],
                    patch["title"],
                    json.dumps(files_changed),
                    len(files_changed),
                    patch["review"]["verdict"],
                    patch["review"]["summary"],
                    patch["test_run"]["exit_code"],
                    patch["test_run"]["duration_seconds"],
                    patch["action"],
                    patch.get("provider_ref", ""),
                    patch.get("risk_level", "medium"),
                    json.dumps(patch.get("risk_reasons", [])),
                    patch.get("artifact_path", ""),
                    patch.get("diff_path", ""),
                    patch.get("test_output_path", ""),
                    int(patch.get("auto_pr_allowed", False)),
                    patch.get("workspace_path", ""),
                    int(patch.get("used_worktree", False)),
                    patch.get("dispatch_note", ""),
                    now,
                ),
            )
            if cur.lastrowid is None:
                raise RuntimeError("SQLite did not return a patch row id")
            return cur.lastrowid

    def recent_patches(self, limit: int = 20) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT id, run_id, task_id, branch, title, files_changed, "
                "file_count, review_verdict, test_exit_code, action, risk_level, "
                "auto_pr_allowed, provider_ref, created_at "
                "FROM patches ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def find_patch(self, identifier: str) -> dict | None:
        query = (
            "SELECT id, run_id, task_id, branch, title, files_changed, file_count, "
            "review_verdict, review_summary, test_exit_code, test_duration, action, "
            "provider_ref, risk_level, risk_reasons, artifact_path, diff_path, "
            "test_output_path, auto_pr_allowed, workspace_path, used_worktree, "
            "dispatch_note, created_at "
            "FROM patches "
        )
        with self._conn() as c:
            if identifier.isdigit():
                row = c.execute(query + "WHERE id = ?", (int(identifier),)).fetchone()
            else:
                row = c.execute(
                    query + "WHERE run_id = ? ORDER BY id DESC LIMIT 1",
                    (identifier,),
                ).fetchone()
        return dict(row) if row is not None else None

    def counts_by_action(self) -> dict[str, int]:
        with self._conn() as c:
            rows = c.execute("SELECT action, COUNT(*) AS n FROM patches GROUP BY action").fetchall()
        return {r["action"]: r["n"] for r in rows}
