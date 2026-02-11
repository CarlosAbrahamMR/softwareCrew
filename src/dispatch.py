"""Decides whether a generated patch ships as a PR, a branch push, or a dry-run.

Single source of truth — consulted by the implementer's tools (via the
ReviewerTool) and by the persist node so the LLM-side label always matches
what the system actually does.
"""

from typing import Literal

from .config import settings
from .state import Priority, Review

Action = Literal["pr", "branch", "dry_run"]

_RANK = {"low": 0, "medium": 1, "high": 2}


def decide(priority: Priority, review: Review) -> Action:
    cfg = settings()
    if cfg.dry_run:
        return "dry_run"
    if cfg.require_passing_review and review["verdict"] != "approve":
        return "branch"
    if cfg.auto_open_pr and _passes_threshold(priority, cfg.auto_open_pr_min_priority):
        return "pr"
    return "branch"


def _passes_threshold(actual: str, minimum: str) -> bool:
    return _RANK.get(actual, -1) >= _RANK.get(minimum, 99)
