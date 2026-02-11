import pytest

from src import config
from src.dispatch import decide
from src.state import Review


def _review(verdict: str = "approve") -> Review:
    return Review(verdict=verdict, summary="ok", blocking_concerns=[])  # type: ignore[typeddict-item]


@pytest.fixture
def cfg(monkeypatch: pytest.MonkeyPatch):
    def _set(**env: str) -> None:
        for k, v in env.items():
            monkeypatch.setenv(k.upper(), v)
        config.reset_settings()

    return _set


def test_dry_run_wins(cfg) -> None:
    cfg(DRY_RUN="true", AUTO_OPEN_PR="true")
    assert decide("high", _review("approve")) == "dry_run"


def test_blocked_review_never_opens_pr(cfg) -> None:
    cfg(DRY_RUN="false", AUTO_OPEN_PR="true", REQUIRE_PASSING_REVIEW="true")
    assert decide("high", _review("blocked")) == "branch"
    assert decide("high", _review("changes_requested")) == "branch"


def test_auto_open_pr_respects_priority(cfg) -> None:
    cfg(
        DRY_RUN="false",
        AUTO_OPEN_PR="true",
        AUTO_OPEN_PR_MIN_PRIORITY="high",
        REQUIRE_PASSING_REVIEW="true",
    )
    assert decide("high", _review("approve")) == "pr"
    assert decide("medium", _review("approve")) == "branch"


def test_auto_open_off_always_branches(cfg) -> None:
    cfg(DRY_RUN="false", AUTO_OPEN_PR="false")
    assert decide("high", _review("approve")) == "branch"
