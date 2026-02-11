from src.config import settings
from src.storage.memory import TaskMemory


def test_memory_degrades_without_api_key(caplog) -> None:
    """No OPENAI_API_KEY -> upsert is a no-op and search returns []."""
    caplog.set_level("DEBUG")
    mem = TaskMemory(settings().memory_path)
    mem.upsert("t1", "Fix bug", "bug", "summary")
    assert mem.count() == 0
    assert mem.search("anything") == []
    assert "embedding skipped" in caplog.text
