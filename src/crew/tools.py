"""Structured tools exposed to the CrewAI agents.

Thin BaseTool wrappers; the actual logic lives in workspace.py so it can
be tested without pulling in crewai.
"""

from __future__ import annotations

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from ..state import ReviewVerdict, TestResult
from ..storage.memory import TaskMemory
from . import workspace as ws
from .workspace import WorkingPatch, WorkingReview

# ----------------------------- read file -----------------------------


class ReadFileInput(BaseModel):
    path: str = Field(..., description="Workspace-relative path to read.")


class ReadFileTool(BaseTool):
    name: str = "read_file"
    description: str = (
        "Read a file from the working copy. Path must be relative to the "
        "workspace root. Returns the file content or an error message."
    )
    args_schema: type[BaseModel] = ReadFileInput

    def _run(self, path: str) -> str:
        return ws.read_file(path)


# ----------------------------- list files -----------------------------


class ListFilesInput(BaseModel):
    pattern: str = Field(
        default="**/*",
        description="Glob pattern relative to the workspace, e.g. 'src/**/*.py'.",
    )
    limit: int = Field(default=50, description="Maximum entries to return.")


class ListFilesTool(BaseTool):
    name: str = "list_files"
    description: str = (
        "List files in the working copy matching a glob pattern. Use this "
        "to find files before reading or editing."
    )
    args_schema: type[BaseModel] = ListFilesInput

    def _run(self, pattern: str = "**/*", limit: int = 50) -> str:
        return ws.list_files(pattern, limit)


# ----------------------------- search code -----------------------------


class SearchCodeInput(BaseModel):
    query: str = Field(..., description="Regular expression to search for.")
    glob: str = Field(default="**/*", description="Limit search to matching files.")
    max_matches: int = Field(default=20, description="Stop after N matches.")


class SearchCodeTool(BaseTool):
    name: str = "search_code"
    description: str = (
        "Grep the working copy for a regular expression. Returns "
        "file:line:snippet entries. Use before reading whole files."
    )
    args_schema: type[BaseModel] = SearchCodeInput

    def _run(self, query: str, glob: str = "**/*", max_matches: int = 20) -> str:
        return ws.search_code(query, glob, max_matches)


# ----------------------------- write file -----------------------------


class WriteFileInput(BaseModel):
    path: str = Field(..., description="Workspace-relative path to write.")
    content: str = Field(..., description="Full new content for the file.")


class WriteFileTool(BaseTool):
    name: str = "write_file"
    description: str = (
        "Stage a complete new version of a file. The change is written to "
        "the workspace immediately so subsequent reads see it, and is also "
        "recorded in the patch that ships at the end of the run. Always "
        "write the FULL new content — no diffs, no placeholders."
    )
    args_schema: type[BaseModel] = WriteFileInput

    _patch: WorkingPatch

    def __init__(self, patch: WorkingPatch) -> None:
        super().__init__()
        self._patch = patch

    def _run(self, path: str, content: str) -> str:
        return ws.write_file(self._patch, path, content)


# ----------------------------- run tests -----------------------------


class RunTestsInput(BaseModel):
    extra_args: str = Field(
        default="",
        description="Optional args appended to the configured test command.",
    )


class RunTestsTool(BaseTool):
    name: str = "run_tests"
    description: str = (
        "Run the project's test command inside the workspace and return the "
        "exit code plus the tail of stdout/stderr. The command and timeout "
        "are configured via TEST_COMMAND and TEST_TIMEOUT_SECONDS."
    )
    args_schema: type[BaseModel] = RunTestsInput

    _last: TestResult | None

    def __init__(self) -> None:
        super().__init__()
        self._last = None

    def _run(self, extra_args: str = "") -> str:
        msg, result = ws.run_tests(extra_args)
        self._last = result
        return msg

    def latest(self) -> TestResult:
        if self._last is None:
            return TestResult(
                command="(not run)",
                exit_code=-1,
                duration_seconds=0.0,
                output_tail="",
            )
        return self._last


# ----------------------------- past tasks (RAG) -----------------------------


class SearchPastTasksInput(BaseModel):
    query: str = Field(..., description="Natural language description of the topic.")
    k: int = Field(default=3, description="Maximum matches to return.")


class SearchPastTasksTool(BaseTool):
    name: str = "search_past_tasks"
    description: str = (
        "Semantic search over previously completed tasks. Returns title, "
        "kind, and a summary of how each was resolved. Use this to recall "
        "prior decisions before re-litigating the same design questions."
    )
    args_schema: type[BaseModel] = SearchPastTasksInput

    _memory: TaskMemory

    def __init__(self, memory: TaskMemory) -> None:
        super().__init__()
        self._memory = memory

    def _run(self, query: str, k: int = 3) -> str:
        hits = self._memory.search(query, k=k)
        if not hits:
            return "(no relevant past tasks found)"
        return "\n\n".join(
            f"[{h.task_id}] {h.title} (kind={h.kind})\n  similarity={h.score:.2f}\n  {h.summary}"
            for h in hits
        )


# ----------------------------- submit review -----------------------------


class SubmitReviewInput(BaseModel):
    verdict: ReviewVerdict = Field(
        ...,
        description=(
            "'approve' if the patch is mergeable as-is, 'changes_requested' "
            "if fixable issues exist, 'blocked' if it should not ship."
        ),
    )
    summary: str = Field(..., description="One paragraph explaining the verdict.")
    blocking_concerns: list[str] = Field(
        default_factory=list,
        description="Concrete issues that must be fixed before merge.",
    )


class SubmitReviewTool(BaseTool):
    name: str = "submit_review"
    description: str = (
        "Record the final review verdict. Call this exactly once after "
        "you've read the patch and run the tests."
    )
    args_schema: type[BaseModel] = SubmitReviewInput

    _review: WorkingReview

    def __init__(self, review: WorkingReview) -> None:
        super().__init__()
        self._review = review

    def _run(
        self,
        verdict: ReviewVerdict,
        summary: str,
        blocking_concerns: list[str] | None = None,
    ) -> str:
        self._review.submit(verdict, summary, blocking_concerns or [])
        return f"review submitted: {verdict}"
