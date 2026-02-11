import json
from pathlib import Path

from src.config import settings
from src.providers.mock import MockProvider
from src.state import FileChange


def test_lists_open_tasks(sample_tasks: Path) -> None:
    p = MockProvider(fixtures_dir=sample_tasks)
    tasks = p.list_open_tasks()
    assert len(tasks) == 1
    assert tasks[0]["title"] == "Fix bug"


def test_fetch_task_by_id(sample_tasks: Path) -> None:
    p = MockProvider(fixtures_dir=sample_tasks)
    task = p.fetch_task("1")
    assert task["author"] == "alice"


def test_comment_writes_jsonl(sample_tasks: Path) -> None:
    p = MockProvider(fixtures_dir=sample_tasks)
    ref = p.comment_on_task("1", "looking into this")
    assert ref.startswith("mock://")
    record = json.loads((settings().data_dir / "comments.jsonl").read_text().strip())
    assert record["task_id"] == "1"
    assert record["body"] == "looking into this"


def test_commit_branch_records_sha(sample_tasks: Path) -> None:
    p = MockProvider(fixtures_dir=sample_tasks)
    changes = [FileChange(path="foo.py", before="", after="print('x')\n")]
    sha = p.commit_to_branch("codecrew/bug/1", "fix bug", changes)
    assert sha.startswith("mock-")
    record = json.loads((settings().data_dir / "branches.jsonl").read_text().strip())
    assert record["branch"] == "codecrew/bug/1"
    assert record["files"] == ["foo.py"]


def test_open_pr_records_payload(sample_tasks: Path) -> None:
    p = MockProvider(fixtures_dir=sample_tasks)
    url = p.open_pull_request("codecrew/bug/1", "Fix bug", "summary", "1")
    assert url.startswith("mock-pr://")
    record = json.loads((settings().data_dir / "pull_requests.jsonl").read_text().strip())
    assert record["task_id"] == "1"
    assert record["title"] == "Fix bug"
