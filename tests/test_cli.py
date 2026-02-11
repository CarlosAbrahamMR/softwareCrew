from types import SimpleNamespace

from typer.testing import CliRunner

from src import cli, config
from src import nodes as nodes_module
from src.config import settings
from src.crew import crew as crew_module
from src.providers import ProviderError
from src.state import FileChange, Patch, Review, Task, TestResult
from src.storage import Database


class _FakeClassifier:
    def invoke(self, _prompt: str):
        return SimpleNamespace(kind="bug", priority="high", reason="specific issue")


class _FakeProvider:
    name = "fake"

    def __init__(self) -> None:
        self.task = Task(
            id="42",
            number=42,
            title="Fix it",
            body="It breaks",
            labels=["bug"],
            author="alice",
            url="https://x/issues/42",
        )

    def list_open_tasks(self, limit: int = 25) -> list[Task]:
        return [self.task]

    def fetch_task(self, task_id: str) -> Task:
        assert task_id == "42"
        return self.task

    def comment_on_task(self, task_id: str, body: str) -> str:
        return f"comment://{task_id}/{len(body)}"

    def commit_to_branch(self, branch: str, message: str, changes: list[FileChange]) -> str:
        return f"sha-{len(branch)}-{len(message)}-{len(changes)}"

    def open_pull_request(self, branch: str, title: str, body: str, task_id: str) -> str:
        return f"pr://{branch}/{task_id}/{len(title)}-{len(body)}"


def _patch(task_id: str, action: str = "branch") -> Patch:
    return Patch(
        task_id=task_id,
        branch=f"codecrew/bug/{task_id}",
        title="bug: Fix it",
        body="implemented",
        changes=[FileChange(path="src/example.py", before="old\n", after="new\n")],
        test_run=TestResult(command="pytest", exit_code=0, duration_seconds=0.1, output_tail="ok"),
        review=Review(verdict="approve", summary="ok", blocking_concerns=[]),
        action=action,  # type: ignore[typeddict-item]
        provider_ref="",
    )


def test_status_reports_unavailable_provider(monkeypatch) -> None:
    def _broken_provider():
        raise ProviderError("missing dependency")

    monkeypatch.setattr(cli, "build_provider", _broken_provider)

    result = CliRunner().invoke(cli.app, ["status"])

    assert result.exit_code == 0
    assert "provider_status" in result.output
    assert "unavailable: missing dependency" in result.output


def test_status_reports_unexpected_provider_error(monkeypatch) -> None:
    def _broken_provider():
        raise RuntimeError("bad credentials")

    monkeypatch.setattr(cli, "build_provider", _broken_provider)

    result = CliRunner().invoke(cli.app, ["status"])

    assert result.exit_code == 0
    assert "error: RuntimeError: bad credentials" in result.output


def test_doctor_reports_missing_workspace() -> None:
    result = CliRunner().invoke(cli.app, ["doctor"])

    assert result.exit_code == 1
    assert "workspace_exists" in result.output
    assert "fail" in result.output
    assert "not ready" in result.output
    assert "Next steps" in result.output
    assert "git clone" in result.output
    assert "./workspace" in result.output


def test_demo_creates_inspectable_patch() -> None:
    result = CliRunner().invoke(cli.app, ["demo"])

    assert result.exit_code == 0
    assert "demo patch ready" in result.output
    rows = Database(settings().db_path).recent_patches()
    assert rows[0]["task_id"] == "demo-1"
    assert rows[0]["action"] == "dry_run"
    assert rows[0]["risk_level"] == "low"

    detail = Database(settings().db_path).find_patch(str(rows[0]["id"]))
    assert detail is not None
    assert detail["diff_path"]
    assert detail["test_output_path"]

    inspect_result = CliRunner().invoke(cli.app, ["inspect", str(rows[0]["id"])])
    assert inspect_result.exit_code == 0
    assert "parse_event_date" in inspect_result.output
    assert "UTC" in inspect_result.output


def test_apply_demo_patch_to_workspace(monkeypatch, tmp_path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "date_utils.py").write_text(
        "from datetime import datetime\n\n\n"
        "def parse_event_date(value: str) -> datetime:\n"
        "    return datetime.fromisoformat(value)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("WORKSPACE_DIR", str(workspace))
    config.reset_settings()
    CliRunner().invoke(cli.app, ["demo"])
    patch_id = str(Database(settings().db_path).recent_patches()[0]["id"])

    check_result = CliRunner().invoke(cli.app, ["apply", patch_id, "--check"])
    apply_result = CliRunner().invoke(cli.app, ["apply", patch_id])

    assert check_result.exit_code == 0
    assert "patch can apply" in check_result.output
    assert apply_result.exit_code == 0
    assert "applied patch" in apply_result.output
    assert "UTC" in (workspace / "src" / "date_utils.py").read_text(encoding="utf-8")


def test_apply_blocks_when_workspace_file_changed(monkeypatch, tmp_path) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "date_utils.py").write_text("local edit\n", encoding="utf-8")
    monkeypatch.setenv("WORKSPACE_DIR", str(workspace))
    config.reset_settings()
    CliRunner().invoke(cli.app, ["demo"])
    patch_id = str(Database(settings().db_path).recent_patches()[0]["id"])

    result = CliRunner().invoke(cli.app, ["apply", patch_id])

    assert result.exit_code == 1
    assert "has changed since the patch was created" in result.output
    assert (workspace / "src" / "date_utils.py").read_text(encoding="utf-8") == "local edit\n"


def test_inspect_prints_patch_and_diff() -> None:
    cfg = settings()
    diff_path = cfg.patches_dir / "run-1-42.diff"
    diff_path.write_text("--- a/a.py\n+++ b/a.py\n@@\n-old\n+new\n", encoding="utf-8")
    patch = Patch(
        task_id="42",
        branch="codecrew/bug/42",
        title="bug: Fix it",
        body="summary",
        changes=[],
        test_run=TestResult(command="pytest", exit_code=0, duration_seconds=0.1, output_tail=""),
        review=Review(verdict="approve", summary="ok", blocking_concerns=[]),
        action="dry_run",
        provider_ref="dry_run://codecrew/bug/42",
        risk_level="low",
        risk_reasons=[],
        diff_path=str(diff_path),
        test_output_path="",
        artifact_path="",
        auto_pr_allowed=True,
    )
    patch_id = Database(cfg.db_path).save_patch("run-1", patch)

    result = CliRunner().invoke(cli.app, ["inspect", str(patch_id)])

    assert result.exit_code == 0
    assert "bug: Fix it" in result.output
    assert "auto_pr_allowed" in result.output
    assert "+new" in result.output


def test_issue_runs_one_task_and_applies_mode_override(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(cli, "build_provider", lambda: _FakeProvider())
    monkeypatch.setattr(nodes_module, "_build_classifier", lambda: _FakeClassifier())
    monkeypatch.setattr(
        crew_module.CodeCrew,
        "work_on",
        lambda _self, triaged: _patch(triaged["task"]["id"], action="branch"),
    )
    config.reset_settings()

    result = CliRunner().invoke(cli.app, ["issue", "42", "--mode", "dry-run"])

    assert result.exit_code == 0
    assert "task=42" in result.output
    rows = Database(settings().db_path).recent_patches()
    assert rows[0]["task_id"] == "42"
    assert rows[0]["action"] == "dry_run"
    assert rows[0]["risk_level"] == "low"


def test_issue_rejects_unknown_mode() -> None:
    result = CliRunner().invoke(cli.app, ["issue", "42", "--mode", "launch"])

    assert result.exit_code == 2
    assert "invalid mode" in result.output
