"""GitHub provider, backed by PyGithub.

The token in `GITHUB_TOKEN` must hold the `repo` scope (or `public_repo`
for open-source repos) — enough to read issues, push branches, and open
pull requests on `GITHUB_REPO`.
"""

from __future__ import annotations

from ..config import settings
from ..state import FileChange, Task
from .base import ProviderError, TaskProvider


class GitHubProvider(TaskProvider):
    name = "github"

    def __init__(self) -> None:
        try:
            from github import Github
        except ImportError as exc:  # pragma: no cover - import-time guard
            raise ProviderError("PyGithub not installed") from exc

        cfg = settings()
        if not cfg.github_token:
            raise ProviderError("GITHUB_TOKEN is required for the github provider")

        self._gh = Github(cfg.github_token, per_page=50)
        self._repo = self._gh.get_repo(cfg.github_repo)

    def list_open_tasks(self, limit: int = 25) -> list[Task]:
        out: list[Task] = []
        for issue in self._repo.get_issues(state="open"):
            if issue.pull_request is not None:
                continue
            out.append(
                Task(
                    id=str(issue.number),
                    number=issue.number,
                    title=issue.title or "",
                    body=issue.body or "",
                    labels=[lbl.name for lbl in issue.labels],
                    author=issue.user.login if issue.user else "",
                    url=issue.html_url,
                )
            )
            if len(out) >= limit:
                break
        return out

    def fetch_task(self, task_id: str) -> Task:
        issue = self._repo.get_issue(int(task_id))
        return Task(
            id=str(issue.number),
            number=issue.number,
            title=issue.title or "",
            body=issue.body or "",
            labels=[lbl.name for lbl in issue.labels],
            author=issue.user.login if issue.user else "",
            url=issue.html_url,
        )

    def comment_on_task(self, task_id: str, body: str) -> str:
        issue = self._repo.get_issue(int(task_id))
        comment = issue.create_comment(body)
        return comment.html_url

    def commit_to_branch(self, branch: str, message: str, changes: list[FileChange]) -> str:
        from github import GithubException, InputGitTreeElement

        base = self._repo.default_branch
        base_ref = self._repo.get_git_ref(f"heads/{base}")
        try:
            branch_ref = self._repo.get_git_ref(f"heads/{branch}")
        except GithubException as exc:
            if getattr(exc, "status", None) != 404:
                raise
            branch_ref = self._repo.create_git_ref(
                ref=f"refs/heads/{branch}",
                sha=base_ref.object.sha,
            )

        parent = self._repo.get_git_commit(branch_ref.object.sha)
        elements = [
            InputGitTreeElement(
                path=change["path"],
                mode="100644",
                type="blob",
                content=change["after"],
            )
            for change in changes
        ]
        tree = self._repo.create_git_tree(elements, base_tree=parent.tree)
        commit = self._repo.create_git_commit(message, tree, [parent])
        branch_ref.edit(commit.sha)
        return commit.sha

    def open_pull_request(self, branch: str, title: str, body: str, task_id: str) -> str:
        body_with_link = f"Closes #{task_id}\n\n{body}"
        pr = self._repo.create_pull(
            title=title,
            body=body_with_link,
            head=branch,
            base=self._repo.default_branch,
        )
        return pr.html_url
