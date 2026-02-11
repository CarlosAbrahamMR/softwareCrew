"""Runtime config. Single source of truth; everything else reads from here."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- credentials ---
    openai_api_key: str = ""
    tavily_api_key: str = ""
    github_token: str = ""

    # owner/name of the repo whose issues the crew works on
    github_repo: str = "owner/repo"

    # local checkout for your personal repo; tasks run in a temporary
    # git worktree derived from this path when possible.
    workspace_dir: Path = Field(default_factory=lambda: ROOT / "workspace")
    use_worktree: bool = True

    # --- task source ---
    provider: Literal["github", "mock"] = "github"

    poll_interval_seconds: int = 300
    model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"

    # Command run by the Reviewer to verify the patch. Executed inside the
    # workspace dir with a hard timeout.
    test_command: str = "pytest -q"
    test_timeout_seconds: int = 120

    # --- dispatch policy ---
    # Skip the provider; patches stay in data/patches/ and PRs are written
    # to data/pull_requests.jsonl instead of being opened.
    dry_run: bool = False

    # Kill switch for autonomous PR opening. When disabled the crew still
    # produces a patch and pushes it to a branch, but the PR is left for a
    # human to open.
    auto_open_pr: bool = False

    # PRs are only opened automatically when triage classified the task at
    # or above this priority. Lower priorities push to branch only.
    auto_open_pr_min_priority: Literal["high", "medium", "low"] = "high"

    # The Reviewer must report "approve" before dispatch will open a PR.
    require_passing_review: bool = True

    # --- paths ---
    data_dir: Path = Field(default_factory=lambda: ROOT / "data")
    fixtures_dir: Path = Field(default_factory=lambda: ROOT / "fixtures")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "codecrew.sqlite"

    @property
    def memory_path(self) -> Path:
        return self.data_dir / "memory.sqlite"

    @property
    def audit_log_path(self) -> Path:
        return self.data_dir / "audit.jsonl"

    @property
    def patches_dir(self) -> Path:
        return self.data_dir / "patches"

    @property
    def worktrees_dir(self) -> Path:
        return self.data_dir / "worktrees"


_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
        _settings.data_dir.mkdir(parents=True, exist_ok=True)
        _settings.patches_dir.mkdir(parents=True, exist_ok=True)
        _settings.worktrees_dir.mkdir(parents=True, exist_ok=True)
    return _settings


def reset_settings() -> None:
    """Test helper — drop the cached singleton so env changes take effect."""
    global _settings
    _settings = None
