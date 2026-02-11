"""Provider protocol — the rest of the system never sees GitHub directly."""

from typing import Protocol, runtime_checkable

from ..state import FileChange, Task


class ProviderError(RuntimeError):
    """Raised for any provider-side failure we want the graph to handle."""


@runtime_checkable
class TaskProvider(Protocol):
    name: str

    def list_open_tasks(self, limit: int = 25) -> list[Task]: ...

    def fetch_task(self, task_id: str) -> Task: ...

    def comment_on_task(self, task_id: str, body: str) -> str:
        """Post a comment on the task. Returns a provider-specific id."""
        ...

    def commit_to_branch(self, branch: str, message: str, changes: list[FileChange]) -> str:
        """Commit the file changes to a new branch. Returns the commit sha."""
        ...

    def open_pull_request(self, branch: str, title: str, body: str, task_id: str) -> str:
        """Open a PR from `branch` and link it to `task_id`. Returns the PR url."""
        ...
