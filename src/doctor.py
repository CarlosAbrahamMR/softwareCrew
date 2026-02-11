"""Personal-use readiness checks for codecrew."""

from __future__ import annotations

from collections.abc import Callable

from .config import settings
from .git_utils import git_ok, git_output
from .providers import ProviderError, TaskProvider, build_provider

DoctorRow = tuple[str, str, str]


def collect_doctor_rows(
    provider_builder: Callable[[], TaskProvider] = build_provider,
) -> list[DoctorRow]:
    cfg = settings()
    rows: list[DoctorRow] = []

    def add(metric: str, ok: bool, detail: str, warn: bool = False) -> None:
        status = "warn" if warn and ok else ("ok" if ok else "fail")
        rows.append((metric, status, detail))

    add("openai_api_key", bool(cfg.openai_api_key), "configured" if cfg.openai_api_key else "missing")
    add("github_token", bool(cfg.github_token), "configured" if cfg.github_token else "missing")
    add("github_repo", cfg.github_repo != "owner/repo", cfg.github_repo)
    add("dry_run", True, str(cfg.dry_run), warn=not cfg.dry_run)
    add("auto_open_pr", True, str(cfg.auto_open_pr), warn=cfg.auto_open_pr)
    add("require_passing_review", cfg.require_passing_review, str(cfg.require_passing_review))
    add("use_worktree", True, str(cfg.use_worktree))

    workspace_exists = cfg.workspace_dir.exists()
    add("workspace_exists", workspace_exists, str(cfg.workspace_dir))
    is_git = workspace_exists and git_ok(cfg.workspace_dir, "rev-parse", "--is-inside-work-tree")
    add("workspace_git_repo", is_git, "git repo" if is_git else "not a git repo")
    dirty = is_git and git_output(cfg.workspace_dir, "status", "--porcelain").strip() != ""
    add("workspace_clean", not dirty, "dirty" if dirty else "clean")
    add("test_command", bool(cfg.test_command.strip()), cfg.test_command or "missing")

    provider_status = "ok"
    try:
        provider = provider_builder()
        provider_status = provider.name
    except ProviderError as exc:
        provider_status = f"unavailable: {exc}"
    except Exception as exc:
        provider_status = f"error: {type(exc).__name__}: {exc}"
    add("provider", provider_status in {"github", "mock"}, provider_status)
    return rows


def doctor_recommendations(rows: list[DoctorRow]) -> list[str]:
    status = {metric: value for metric, value, _ in rows}
    out: list[str] = []
    if status.get("openai_api_key") == "fail":
        out.append("Set `OPENAI_API_KEY` in `.env` so the agents can plan, patch, and review.")
    if status.get("github_token") == "fail":
        out.append("Set `GITHUB_TOKEN` with repo access, or use `PROVIDER=mock` for local testing.")
    if status.get("github_repo") == "fail":
        out.append("Set `GITHUB_REPO=owner/name` for the personal repo you want codecrew to help with.")
    if status.get("workspace_exists") == "fail":
        out.append("Clone your repo into `WORKSPACE_DIR`, for example `git clone <url> ./workspace`.")
    if status.get("workspace_git_repo") == "fail":
        out.append("Point `WORKSPACE_DIR` at a git checkout so codecrew can use isolated worktrees.")
    if status.get("workspace_clean") == "fail":
        out.append("Commit, stash, or move your local changes before running codecrew on that repo.")
    if status.get("test_command") == "fail":
        out.append("Set `TEST_COMMAND` to the command you normally trust before merging changes.")
    if status.get("provider") == "fail":
        out.append("Fix provider credentials/config, then re-run `python -m src.cli doctor`.")
    if status.get("dry_run") == "warn":
        out.append("For first runs, set `DRY_RUN=true` or use `python -m src.cli issue <id> --mode dry-run`.")
    if status.get("auto_open_pr") == "warn":
        out.append("Keep `AUTO_OPEN_PR=false` until `demo`, `doctor`, and a dry-run issue look right.")
    return out
