"""Apply inspected dry-run patches to the configured personal workspace."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from .config import settings
from .state import Patch
from .storage import Database


@dataclass
class ApplyResult:
    applied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def apply_patch_artifact(identifier: str, *, force: bool = False, check: bool = False) -> ApplyResult:
    cfg = settings()
    row = Database(cfg.db_path).find_patch(identifier)
    if row is None:
        return ApplyResult(errors=[f"patch not found: {identifier}"])
    artifact_path = Path(row.get("artifact_path") or "")
    if not artifact_path.exists():
        return ApplyResult(errors=[f"patch artifact not found: {artifact_path}"])

    patch = _load_patch(artifact_path)
    workspace = cfg.workspace_dir.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    result = ApplyResult()

    for change in patch["changes"]:
        target = (workspace / change["path"]).resolve()
        if workspace not in target.parents and target != workspace:
            result.errors.append(f"path escapes workspace: {change['path']}")
            continue

        current_exists = target.exists()
        current = target.read_text(encoding="utf-8") if current_exists else ""
        before = change["before"]
        if current != before and not force:
            result.errors.append(
                f"{change['path']} has changed since the patch was created; use --force to overwrite"
            )
            continue

        if check:
            result.skipped.append(change["path"])
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(change["after"], encoding="utf-8")
        result.applied.append(change["path"])

    return result


def _load_patch(path: Path) -> Patch:
    return cast(Patch, json.loads(path.read_text(encoding="utf-8")))
