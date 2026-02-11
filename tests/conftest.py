from pathlib import Path

import pytest

from src import config


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own data dir + a clean settings singleton."""
    monkeypatch.setenv("PROVIDER", "mock")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("AUTO_OPEN_PR", "false")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    config.reset_settings()
    yield tmp_path
    config.reset_settings()


@pytest.fixture
def sample_tasks(tmp_path: Path) -> Path:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "tasks.json").write_text(
        '[{"id": "1", "number": 1, "title": "Fix bug", '
        '"body": "It crashes", "labels": ["bug"], '
        '"author": "alice", "url": "https://x/issues/1"}]',
        encoding="utf-8",
    )
    return fixtures
