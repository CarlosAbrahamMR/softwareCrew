from src.config import settings
from src.state import Patch, Review, Task, TestResult, TriagedTask
from src.storage.db import Database


def _triaged(tid: str = "42") -> TriagedTask:
    return TriagedTask(
        task=Task(
            id=tid,
            number=int(tid),
            title="Fix it",
            body="please",
            labels=["bug"],
            author="alice",
            url="https://x/issues/42",
        ),
        kind="bug",
        priority="high",
        reason="concrete repro",
    )


def _patch(action: str = "pr", verdict: str = "approve") -> Patch:
    return Patch(
        task_id="42",
        branch="codecrew/bug/42",
        title="bug: Fix it",
        body="summary text",
        changes=[],
        test_run=TestResult(command="pytest", exit_code=0, duration_seconds=1.2, output_tail=""),
        review=Review(verdict=verdict, summary="LGTM", blocking_concerns=[]),  # type: ignore[typeddict-item]
        action=action,  # type: ignore[typeddict-item]
        provider_ref="mock-pr://x",
    )


def test_mark_processed_is_idempotent() -> None:
    db = Database(settings().db_path)
    db.mark_processed([_triaged("42")])
    db.mark_processed([_triaged("42")])
    assert db.processed_ids() == {"42"}


def test_save_patch_roundtrip() -> None:
    db = Database(settings().db_path)
    patch = _patch()
    patch["risk_level"] = "low"
    patch["risk_reasons"] = []
    patch["diff_path"] = "data/patches/run-1-42.diff"
    patch["test_output_path"] = "data/patches/run-1-42.test.txt"
    patch["artifact_path"] = "data/patches/run-1-42.json"
    patch["auto_pr_allowed"] = True
    pid = db.save_patch("run-1", patch)
    assert pid > 0
    rows = db.recent_patches()
    assert len(rows) == 1
    assert rows[0]["action"] == "pr"
    assert rows[0]["review_verdict"] == "approve"
    assert rows[0]["test_exit_code"] == 0
    assert rows[0]["risk_level"] == "low"

    detail = db.find_patch(str(pid))
    assert detail is not None
    assert detail["diff_path"].endswith(".diff")
    assert detail["auto_pr_allowed"] == 1


def test_counts_by_action() -> None:
    db = Database(settings().db_path)
    db.save_patch("run-1", _patch(action="pr"))
    db.save_patch("run-1", _patch(action="branch"))
    db.save_patch("run-1", _patch(action="branch"))
    assert db.counts_by_action() == {"pr": 1, "branch": 2}
