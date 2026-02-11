from src import config
from src.nodes import Nodes, _build_classifier
from src.state import Task, TriagedTask


def _task(tid: str = "1") -> Task:
    return Task(
        id=tid,
        number=int(tid),
        title="t",
        body="b",
        labels=[],
        author="x",
        url="https://x/issues/" + tid,
    )


def _triaged(priority: str = "high") -> TriagedTask:
    return TriagedTask(
        task=_task(),
        kind="bug",  # type: ignore[typeddict-item]
        priority=priority,  # type: ignore[typeddict-item]
        reason="ok",
    )


def test_has_tasks_routes_correctly() -> None:
    assert Nodes.has_tasks({"tasks": []}) == "end"
    assert Nodes.has_tasks({"tasks": [_task()]}) == "triage"


def test_has_actionable_skips_when_all_skip() -> None:
    assert Nodes.has_actionable({"triaged": [_triaged("skip")]}) == "persist"


def test_has_actionable_works_when_any_real() -> None:
    assert Nodes.has_actionable({"triaged": [_triaged("skip"), _triaged("high")]}) == "work"


def test_classifier_falls_back_without_openai_key(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    config.reset_settings()

    result = _build_classifier().invoke("Title: Fix crash\nLabels: bug\nBody:\nIt crashes")

    assert result.kind == "bug"
    assert result.priority == "high"
    assert result.reason.startswith("offline fallback:")
