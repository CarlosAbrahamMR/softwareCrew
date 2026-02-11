from types import SimpleNamespace

from src import config
from src import nodes as nodes_module
from src.config import settings
from src.crew import crew as crew_module
from src.graph import build_app
from src.nodes import Nodes
from src.state import FileChange, Patch, Review, Task, TestResult, TriagedTask
from src.storage import Database, TaskMemory


class _FakeClassifier:
    def invoke(self, _prompt: str):
        return SimpleNamespace(kind="bug", priority="high", reason="repro is concrete")


def _patch(task_id: str, changes: list[FileChange] | None = None) -> Patch:
    return Patch(
        task_id=task_id,
        branch=f"codecrew/bug/{task_id}",
        title="bug: Fix bug",
        body="implemented",
        changes=changes
        if changes is not None
        else [FileChange(path="src/example.py", before="old\n", after="new\n")],
        test_run=TestResult(command="pytest -q", exit_code=0, duration_seconds=0.1, output_tail=""),
        review=Review(verdict="approve", summary="looks good", blocking_concerns=[]),
        action="dry_run",
        provider_ref="",
    )


class _CaptureProvider:
    name = "capture"

    def __init__(self) -> None:
        self.pr_body = ""
        self.pr_count = 0
        self.branch_count = 0

    def list_open_tasks(self, limit: int = 25) -> list[Task]:
        return [_task()]

    def fetch_task(self, task_id: str) -> Task:
        return _task(task_id)

    def comment_on_task(self, task_id: str, body: str) -> str:
        return f"comment://{task_id}/{len(body)}"

    def commit_to_branch(self, branch: str, message: str, changes: list[FileChange]) -> str:
        self.branch_count += 1
        return "sha123456"

    def open_pull_request(self, branch: str, title: str, body: str, task_id: str) -> str:
        self.pr_count += 1
        self.pr_body = body
        return f"https://example.test/pr/{task_id}"


def _task(task_id: str = "1") -> Task:
    return Task(
        id=task_id,
        number=int(task_id),
        title="Fix bug",
        body="It crashes",
        labels=["bug"],
        author="alice",
        url=f"https://x/issues/{task_id}",
    )


def _triaged(task_id: str = "1") -> TriagedTask:
    return TriagedTask(
        task=_task(task_id),
        kind="bug",
        priority="high",
        reason="repro is concrete",
    )


def test_once_graph_processes_fixture_task_without_real_llm_or_github(
    sample_tasks, monkeypatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(nodes_module, "_build_classifier", lambda: _FakeClassifier())
    monkeypatch.setattr(
        crew_module.CodeCrew,
        "work_on",
        lambda _self, triaged: _patch(triaged["task"]["id"]),
    )
    config.reset_settings()

    final = build_app().invoke({})

    db = Database(settings().db_path)
    assert final["processed_task_ids"] == ["1"]
    assert final["retry_task_ids"] == []
    assert db.processed_ids() == {"1"}
    rows = db.recent_patches()
    assert rows[0]["provider_ref"].startswith("dry_run://codecrew/bug/1")
    artifacts = list(settings().patches_dir.glob("*.json"))
    assert len(artifacts) == 1


def test_failed_work_is_left_for_retry(sample_tasks, monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(nodes_module, "_build_classifier", lambda: _FakeClassifier())

    def _raise(_self, _triaged):
        raise RuntimeError("agent failed")

    monkeypatch.setattr(crew_module.CodeCrew, "work_on", _raise)
    config.reset_settings()

    final = build_app().invoke({})

    db = Database(settings().db_path)
    assert final["processed_task_ids"] == []
    assert final["retry_task_ids"] == ["1"]
    assert db.processed_ids() == set()
    assert db.recent_patches() == []


def test_missing_openai_key_leaves_actionable_tasks_for_retry(sample_tasks, monkeypatch) -> None:
    monkeypatch.setattr(nodes_module, "_build_classifier", lambda: _FakeClassifier())
    monkeypatch.setattr(
        crew_module.CodeCrew,
        "work_on",
        lambda _self, _triaged: (_ for _ in ()).throw(AssertionError("should not run crew")),
    )
    config.reset_settings()

    final = build_app().invoke({})

    db = Database(settings().db_path)
    assert final["processed_task_ids"] == []
    assert final["retry_task_ids"] == ["1"]
    assert db.processed_ids() == set()
    assert db.recent_patches() == []


def test_no_change_patch_is_left_for_retry(sample_tasks, monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(nodes_module, "_build_classifier", lambda: _FakeClassifier())
    monkeypatch.setattr(
        crew_module.CodeCrew,
        "work_on",
        lambda _self, triaged: _patch(triaged["task"]["id"], changes=[]),
    )
    config.reset_settings()

    final = build_app().invoke({})

    db = Database(settings().db_path)
    assert final["processed_task_ids"] == []
    assert final["retry_task_ids"] == ["1"]
    assert db.processed_ids() == set()
    rows = db.recent_patches()
    assert rows[0]["provider_ref"] == "retry://no-changes"


def test_pr_dispatch_uses_reviewable_personal_pr_body() -> None:
    provider = _CaptureProvider()
    db = Database(settings().db_path)
    nodes = Nodes(provider=provider, db=db, memory=TaskMemory(settings().memory_path))
    patch = _patch("1")
    patch["action"] = "pr"

    final = nodes.persist({"run_id": "run-1", "triaged": [_triaged("1")], "patches": [patch]})

    assert final["processed_task_ids"] == ["1"]
    assert provider.pr_count == 1
    assert "Personal codecrew run" in provider.pr_body
    assert "## Verification" in provider.pr_body
    assert "- Command: `pytest -q`" in provider.pr_body
    assert "## Risk" in provider.pr_body
    row = db.find_patch("run-1")
    assert row is not None
    assert row["dispatch_note"] == "Opened controlled PR after tests, review, and risk checks."


def test_auto_pr_blocked_by_risk_is_pushed_as_branch_with_note() -> None:
    provider = _CaptureProvider()
    db = Database(settings().db_path)
    nodes = Nodes(provider=provider, db=db, memory=TaskMemory(settings().memory_path))
    patch = _patch(
        "1",
        changes=[FileChange(path=".github/workflows/ci.yml", before="old\n", after="new\n")],
    )
    patch["action"] = "pr"

    final = nodes.persist({"run_id": "run-1", "triaged": [_triaged("1")], "patches": [patch]})

    assert final["processed_task_ids"] == ["1"]
    assert provider.pr_count == 0
    assert provider.branch_count == 1
    row = db.find_patch("run-1")
    assert row is not None
    assert row["action"] == "branch"
    assert row["risk_level"] == "high"
    assert row["dispatch_note"].startswith("Auto PR blocked:")
