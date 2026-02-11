import sys
from types import SimpleNamespace

from src import config
from src.providers.github import GitHubProvider
from src.state import FileChange


class _FakeIssue:
    def __init__(self) -> None:
        self.id = 987654321
        self.number = 42
        self.title = "Fix production bug"
        self.body = "Details"
        self.labels = [SimpleNamespace(name="bug")]
        self.user = SimpleNamespace(login="alice")
        self.html_url = "https://github.test/owner/repo/issues/42"
        self.pull_request = None


class _FakeGithubError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f"github status {status}")
        self.status = status


class _FakeInputGitTreeElement:
    def __init__(self, path: str, mode: str, type: str, content: str) -> None:
        self.path = path
        self.mode = mode
        self.type = type
        self.content = content


class _FakeRef:
    def __init__(self, sha: str) -> None:
        self.object = SimpleNamespace(sha=sha)
        self.edited_to = ""

    def edit(self, sha: str) -> None:
        self.edited_to = sha
        self.object.sha = sha


class _FakeRepo:
    default_branch = "main"

    def __init__(self) -> None:
        self.branch_ref: _FakeRef | None = None
        self.created_ref: tuple[str, str] | None = None
        self.tree_elements = []
        self.commit_message = ""

    def get_issues(self, state: str):
        assert state == "open"
        return [_FakeIssue()]

    def get_git_ref(self, ref: str):
        if ref == "heads/main":
            return _FakeRef("base-sha")
        if ref == "heads/codecrew/bug/42" and self.branch_ref is not None:
            return self.branch_ref
        raise _FakeGithubError(404)

    def create_git_ref(self, ref: str, sha: str):
        self.created_ref = (ref, sha)
        self.branch_ref = _FakeRef(sha)
        return self.branch_ref

    def get_git_commit(self, sha: str):
        return SimpleNamespace(sha=sha, tree=SimpleNamespace(sha=f"tree-for-{sha}"))

    def create_git_tree(self, elements, base_tree):
        self.tree_elements = elements
        self.base_tree = base_tree
        return SimpleNamespace(sha="new-tree")

    def create_git_commit(self, message: str, tree, parents):
        self.commit_message = message
        self.commit_tree = tree
        self.commit_parents = parents
        return SimpleNamespace(sha="new-sha")


class _FakeGithub:
    repo = _FakeRepo()

    def __init__(self, token: str, per_page: int) -> None:
        assert token == "token"
        assert per_page == 50

    def get_repo(self, name: str):
        assert name == "owner/repo"
        return self.repo


def _install_fake_github(monkeypatch) -> None:
    _FakeGithub.repo = _FakeRepo()
    monkeypatch.setitem(
        sys.modules,
        "github",
        SimpleNamespace(
            Github=_FakeGithub,
            GithubException=_FakeGithubError,
            InputGitTreeElement=_FakeInputGitTreeElement,
        ),
    )


def test_github_tasks_use_issue_number_as_task_id(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPO", "owner/repo")
    config.reset_settings()
    _install_fake_github(monkeypatch)

    tasks = GitHubProvider().list_open_tasks()

    assert tasks[0]["id"] == "42"
    assert tasks[0]["number"] == 42


def test_commit_to_branch_creates_one_tree_commit(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPO", "owner/repo")
    config.reset_settings()
    _install_fake_github(monkeypatch)
    provider = GitHubProvider()

    sha = provider.commit_to_branch(
        branch="codecrew/bug/42",
        message="fix bug",
        changes=[
            FileChange(path="a.py", before="old", after="new"),
            FileChange(path="b.py", before="", after="created"),
        ],
    )

    repo = _FakeGithub.repo
    assert sha == "new-sha"
    assert repo.created_ref == ("refs/heads/codecrew/bug/42", "base-sha")
    assert repo.commit_message == "fix bug"
    assert repo.branch_ref is not None
    assert repo.branch_ref.edited_to == "new-sha"
    assert [(e.path, e.content) for e in repo.tree_elements] == [
        ("a.py", "new"),
        ("b.py", "created"),
    ]
