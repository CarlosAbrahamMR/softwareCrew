"""Workflow state passed between LangGraph nodes."""

from typing import Literal, TypedDict

Priority = Literal["high", "medium", "low", "skip"]
TaskKind = Literal["bug", "feature", "refactor", "docs", "chore"]
DispatchAction = Literal["pr", "branch", "dry_run"]
ReviewVerdict = Literal["approve", "changes_requested", "blocked"]
RiskLevel = Literal["low", "medium", "high"]


class Task(TypedDict):
    id: str
    number: int  # provider-side issue number
    title: str
    body: str
    labels: list[str]
    author: str
    url: str


class TriagedTask(TypedDict):
    task: Task
    kind: TaskKind
    priority: Priority
    reason: str


class FileChange(TypedDict):
    path: str
    before: str
    after: str


class TestResult(TypedDict):
    command: str
    exit_code: int
    duration_seconds: float
    output_tail: str


class Review(TypedDict):
    verdict: ReviewVerdict
    summary: str
    blocking_concerns: list[str]


class PatchMetadata(TypedDict, total=False):
    risk_level: RiskLevel
    risk_reasons: list[str]
    artifact_path: str
    diff_path: str
    test_output_path: str
    auto_pr_allowed: bool
    workspace_path: str
    used_worktree: bool
    dispatch_note: str


class Patch(PatchMetadata):
    task_id: str
    branch: str
    title: str
    body: str
    changes: list[FileChange]
    test_run: TestResult
    review: Review
    action: DispatchAction
    provider_ref: str


class CodecrewState(TypedDict, total=False):
    run_id: str
    tasks: list[Task]
    triaged: list[TriagedTask]
    patches: list[Patch]
    processed_task_ids: list[str]
    retry_task_ids: list[str]
