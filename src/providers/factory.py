from ..config import settings
from .base import TaskProvider


def build_provider() -> TaskProvider:
    cfg = settings()
    if cfg.provider == "github":
        from .github import GitHubProvider

        return GitHubProvider()
    from .mock import MockProvider

    return MockProvider(fixtures_dir=cfg.fixtures_dir)
