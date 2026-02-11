"""Workspace primitives: file I/O confined to the configured workspace dir.

These are plain functions so they can be unit-tested without spinning up
crewai. The BaseTool wrappers in tools.py are thin adapters.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ..config import settings
from ..state import FileChange, Review, ReviewVerdict, TestResult


@dataclass
class WorkingPatch:
    """Captures file changes the Implementer stages via WriteFileTool."""

    task_id: str
    workspace: Path
    changes: dict[str, str] = field(default_factory=dict)
    originals: dict[str, str] = field(default_factory=dict)
    original_existed: dict[str, bool] = field(default_factory=dict)

    def stage(
        self,
        relative_path: str,
        new_content: str,
        original_content: str = "",
        original_exists: bool = False,
    ) -> None:
        self.originals.setdefault(relative_path, original_content)
        self.original_existed.setdefault(relative_path, original_exists)
        self.changes[relative_path] = new_content

    def has_changes(self) -> bool:
        return bool(self.changes)

    def to_file_changes(self) -> list[FileChange]:
        out: list[FileChange] = []
        for path, after in self.changes.items():
            before = self.originals.get(path, "")
            out.append(FileChange(path=path, before=before, after=after))
        return out

    def restore(self) -> None:
        """Restore changed files to their original local workspace contents."""
        for path, before in self.originals.items():
            target = safe_path(path)
            if not self.original_existed.get(path, False):
                if target.exists():
                    target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(before, encoding="utf-8")


@dataclass
class WorkingReview:
    """Captures the Reviewer's verdict via SubmitReviewTool."""

    verdict: ReviewVerdict = "blocked"
    summary: str = "no review submitted"
    blocking_concerns: list[str] = field(default_factory=list)
    submitted: bool = False

    def submit(self, verdict: ReviewVerdict, summary: str, blocking_concerns: list[str]) -> None:
        self.verdict = verdict
        self.summary = summary
        self.blocking_concerns = blocking_concerns
        self.submitted = True

    def to_review(self) -> Review:
        return Review(
            verdict=self.verdict,
            summary=self.summary,
            blocking_concerns=list(self.blocking_concerns),
        )


@dataclass
class WorkspaceSession:
    """Temporary workspace for one personal task run."""

    path: Path
    used_worktree: bool
    cleanup_path: Path | None = None


@contextmanager
def task_workspace(task_id: str) -> Iterator[WorkspaceSession]:
    """Run a task in a git worktree when the configured workspace supports it."""
    cfg = settings()
    original_workspace = cfg.workspace_dir
    session = _create_worktree(task_id) if cfg.use_worktree else None
    if session is None:
        yield WorkspaceSession(path=original_workspace, used_worktree=False)
        return

    cfg.workspace_dir = session.path
    try:
        yield session
    finally:
        cfg.workspace_dir = original_workspace
        _remove_worktree(original_workspace, session)


def _create_worktree(task_id: str) -> WorkspaceSession | None:
    cfg = settings()
    base = cfg.workspace_dir
    if not base.exists() or not _git_ok(base, "rev-parse", "--is-inside-work-tree"):
        return None

    safe_task = re.sub(r"[^a-zA-Z0-9_.-]+", "-", task_id).strip("-") or "task"
    target = cfg.worktrees_dir / f"{safe_task}-{uuid.uuid4().hex[:8]}"
    target.parent.mkdir(parents=True, exist_ok=True)
    proc = _git(base, "worktree", "add", "--detach", str(target), "HEAD")
    if proc.returncode != 0:
        return None
    return WorkspaceSession(path=target, used_worktree=True, cleanup_path=target)


def _remove_worktree(base: Path, session: WorkspaceSession) -> None:
    if not session.cleanup_path:
        return
    proc = _git(base, "worktree", "remove", "--force", str(session.cleanup_path))
    if proc.returncode != 0 and session.cleanup_path.exists():
        shutil.rmtree(session.cleanup_path, ignore_errors=True)
    _git(base, "worktree", "prune")


def _git_ok(cwd: Path, *args: str) -> bool:
    return _git(cwd, *args).returncode == 0


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(args=["git", *args], returncode=1, stderr=str(exc))


# ----------------------------- safe path -----------------------------


def safe_path(relative: str) -> Path:
    """Resolve a relative path against the workspace, forbidding escapes."""
    workspace = settings().workspace_dir.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    candidate = (workspace / relative).resolve()
    if workspace not in candidate.parents and candidate != workspace:
        raise ValueError(f"path escapes workspace: {relative}")
    return candidate


# ----------------------------- read ----------------------------------


def read_file(path: str) -> str:
    try:
        target = safe_path(path)
    except ValueError as exc:
        return f"error: {exc}"
    if not target.exists():
        return f"error: {path} does not exist"
    return target.read_text(encoding="utf-8", errors="replace")


# ----------------------------- list ----------------------------------


def list_files(pattern: str = "**/*", limit: int = 50) -> str:
    workspace = settings().workspace_dir.resolve()
    if not workspace.exists():
        return "(workspace is empty)"
    matches = sorted(
        str(p.relative_to(workspace)).replace("\\", "/")
        for p in workspace.glob(pattern)
        if p.is_file()
    )
    if not matches:
        return "(no matches)"
    return "\n".join(matches[:limit])


# ----------------------------- search --------------------------------


def search_code(query: str, glob: str = "**/*", max_matches: int = 20) -> str:
    try:
        pattern = re.compile(query)
    except re.error as exc:
        return f"error: bad regex: {exc}"
    workspace = settings().workspace_dir.resolve()
    if not workspace.exists():
        return "(workspace is empty)"

    hits: list[str] = []
    for path in sorted(workspace.glob(glob)):
        if not path.is_file():
            continue
        rel = str(path.relative_to(workspace)).replace("\\", "/")
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for i, line in enumerate(lines, start=1):
            if pattern.search(line):
                hits.append(f"{rel}:{i}:{line.strip()[:200]}")
                if len(hits) >= max_matches:
                    return "\n".join(hits)
    return "\n".join(hits) if hits else "(no matches)"


# ----------------------------- write ---------------------------------


def write_file(patch: WorkingPatch, path: str, content: str) -> str:
    try:
        target = safe_path(path)
    except ValueError as exc:
        return f"error: {exc}"
    original_exists = target.exists()
    before = target.read_text(encoding="utf-8") if original_exists else ""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    patch.stage(path, content, before, original_exists)
    return f"wrote {path} ({len(content)} bytes); staged in patch"


# ----------------------------- run tests -----------------------------


def run_tests(extra_args: str = "") -> tuple[str, TestResult]:
    cfg = settings()
    if not cfg.workspace_dir.exists():
        output = f"workspace does not exist: {cfg.workspace_dir}"
        result = TestResult(
            command=cfg.test_command,
            exit_code=-1,
            duration_seconds=0.0,
            output_tail=output,
        )
        return f"error: {output}", result
    if re.search(r"[&|;<>\r\n]", extra_args):
        output = "unsafe characters in extra test args"
        result = TestResult(
            command=cfg.test_command,
            exit_code=-1,
            duration_seconds=0.0,
            output_tail=output,
        )
        return f"error: {output}", result
    cmd = cfg.test_command + (f" {extra_args}" if extra_args else "")
    started = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=cfg.workspace_dir,
            shell=True,
            capture_output=True,
            text=True,
            timeout=cfg.test_timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        result = TestResult(
            command=cmd,
            exit_code=-1,
            duration_seconds=float(cfg.test_timeout_seconds),
            output_tail="TIMEOUT",
        )
        return (
            f"error: test command timed out after {cfg.test_timeout_seconds}s",
            result,
        )

    duration = time.monotonic() - started
    output = (proc.stdout + proc.stderr)[-4000:]
    result = TestResult(
        command=cmd,
        exit_code=proc.returncode,
        duration_seconds=duration,
        output_tail=output,
    )
    msg = f"exit_code={proc.returncode} duration={duration:.1f}s\n\n--- output tail ---\n{output}"
    return msg, result
