"""LangGraph nodes."""

from __future__ import annotations

import json
import logging
import re
import uuid
from difflib import unified_diff
from typing import Literal

from pydantic import BaseModel, Field, SecretStr

from .config import settings
from .providers import TaskProvider
from .state import CodecrewState, Patch, TriagedTask
from .storage import Database, TaskMemory, audit

log = logging.getLogger(__name__)


class _TriageOutput(BaseModel):
    kind: Literal["bug", "feature", "refactor", "docs", "chore"] = Field(
        ..., description="Best-fit category."
    )
    priority: Literal["high", "medium", "low", "skip"] = Field(
        ..., description="'skip' = noise (out of scope, duplicate, spam)."
    )
    reason: str = Field(..., description="One short sentence, concrete.")


class Nodes:
    def __init__(
        self,
        provider: TaskProvider,
        db: Database,
        memory: TaskMemory,
    ) -> None:
        self._provider = provider
        self._db = db
        self._memory = memory

    # ---------- fetch ----------

    def fetch_tasks(self, state: CodecrewState) -> CodecrewState:
        run_id = state.get("run_id") or uuid.uuid4().hex[:8]
        log.info("[%s] fetching open tasks via %s", run_id, self._provider.name)
        audit("fetch.start", run_id=run_id, provider=self._provider.name)

        seen = self._db.processed_ids()
        fresh = [t for t in self._provider.list_open_tasks() if t["id"] not in seen]

        log.info("[%s] %d new task(s)", run_id, len(fresh))
        audit("fetch.done", run_id=run_id, fresh=len(fresh))
        return {**state, "run_id": run_id, "tasks": fresh}

    @staticmethod
    def has_tasks(state: CodecrewState) -> str:
        return "triage" if state.get("tasks") else "end"

    # ---------- triage ----------

    def triage(self, state: CodecrewState) -> CodecrewState:
        run_id = state["run_id"]
        triaged: list[TriagedTask] = []
        classifier = _build_classifier()

        for task in state.get("tasks", []):
            try:
                result = classifier.invoke(
                    "Classify the following task by kind and priority.\n\n"
                    f"Title: {task['title']}\n"
                    f"Labels: {', '.join(task['labels']) or '(none)'}\n"
                    f"Body:\n{task['body'][:1500]}"
                )
                kind, priority, reason = result.kind, result.priority, result.reason
            except Exception as exc:
                log.warning("[%s] triage failed for %s: %s", run_id, task["id"], exc)
                kind, priority, reason = "chore", "low", "fallback: classifier error"

            triaged.append(TriagedTask(task=task, kind=kind, priority=priority, reason=reason))
            audit(
                "triage.classified",
                run_id=run_id,
                task_id=task["id"],
                kind=kind,
                priority=priority,
                reason=reason,
            )

        log.info(
            "[%s] triage: %s",
            run_id,
            ", ".join(f"{t['task']['id']}={t['kind']}/{t['priority']}" for t in triaged),
        )
        return {**state, "triaged": triaged}

    @staticmethod
    def has_actionable(state: CodecrewState) -> str:
        actionable = [t for t in state.get("triaged", []) if t["priority"] != "skip"]
        return "work" if actionable else "persist"

    # ---------- work (plan + implement + review) ----------

    def work(self, state: CodecrewState) -> CodecrewState:
        from .crew.crew import CodeCrew

        run_id = state["run_id"]
        patches: list[Patch] = []
        retry_task_ids = set(state.get("retry_task_ids", []))
        actionable = [t for t in state["triaged"] if t["priority"] != "skip"]
        if not settings().openai_api_key:
            for triaged in actionable:
                retry_task_ids.add(triaged["task"]["id"])
                audit(
                    "patch.skipped_no_credentials",
                    run_id=run_id,
                    task_id=triaged["task"]["id"],
                )
            log.warning(
                "[%s] OPENAI_API_KEY is not configured; left %d task(s) retryable",
                run_id,
                len(actionable),
            )
            return {**state, "patches": patches, "retry_task_ids": sorted(retry_task_ids)}

        crew = CodeCrew(self._memory)
        for triaged in actionable:
            log.info(
                "[%s] working on %s (%s/%s)",
                run_id,
                triaged["task"]["id"],
                triaged["kind"],
                triaged["priority"],
            )
            try:
                patch = crew.work_on(triaged)
                patches.append(patch)
                audit(
                    "patch.produced",
                    run_id=run_id,
                    task_id=triaged["task"]["id"],
                    files=len(patch["changes"]),
                    verdict=patch["review"]["verdict"],
                    action=patch["action"],
                )
            except Exception as exc:
                log.exception("[%s] crew failed: %s", run_id, exc)
                retry_task_ids.add(triaged["task"]["id"])
                audit(
                    "patch.failed",
                    run_id=run_id,
                    task_id=triaged["task"]["id"],
                    error=str(exc),
                )
        return {**state, "patches": patches, "retry_task_ids": sorted(retry_task_ids)}

    # ---------- dispatch + persist ----------

    def persist(self, state: CodecrewState) -> CodecrewState:
        run_id = state["run_id"]
        triaged = state.get("triaged", [])
        patches = state.get("patches", [])
        retry_task_ids = set(state.get("retry_task_ids", []))
        completed_patch_ids: set[str] = set()

        for patch in patches:
            _apply_risk_assessment(patch)
            if not patch["changes"]:
                patch["provider_ref"] = "retry://no-changes"
                patch["dispatch_note"] = "No file changes were captured; task remains retryable."
                retry_task_ids.add(patch["task_id"])
                audit(
                    "dispatch.no_changes",
                    run_id=run_id,
                    task_id=patch["task_id"],
                    action=patch["action"],
                )
                continue
            if patch["action"] == "pr" and not patch.get("auto_pr_allowed", False):
                patch["action"] = "branch"
                patch["dispatch_note"] = _auto_pr_blocked_note(patch)
                audit(
                    "dispatch.pr_blocked_by_risk",
                    run_id=run_id,
                    task_id=patch["task_id"],
                    risk_level=patch.get("risk_level", "medium"),
                    reasons=patch.get("risk_reasons", []),
                )
            try:
                patch["provider_ref"] = self._dispatch(patch)
                completed_patch_ids.add(patch["task_id"])
            except Exception as exc:
                patch["provider_ref"] = f"error://dispatch/{type(exc).__name__}"
                patch["dispatch_note"] = f"Dispatch failed: {type(exc).__name__}: {exc}"
                retry_task_ids.add(patch["task_id"])
                log.exception("[%s] dispatch failed for %s: %s", run_id, patch["task_id"], exc)
                audit(
                    "dispatch.failed",
                    run_id=run_id,
                    task_id=patch["task_id"],
                    action=patch["action"],
                    error=str(exc),
                )

        processed = [
            t
            for t in triaged
            if t["priority"] == "skip"
            or (t["task"]["id"] in completed_patch_ids and t["task"]["id"] not in retry_task_ids)
        ]
        for patch in patches:
            try:
                self._write_patch_artifact(run_id, patch)
            except OSError as exc:
                log.warning(
                    "[%s] failed to write patch artifact for %s: %s",
                    run_id,
                    patch["task_id"],
                    exc,
                )
                audit(
                    "persist.artifact_failed",
                    run_id=run_id,
                    task_id=patch["task_id"],
                    error=str(exc),
                )
            self._db.save_patch(run_id, patch)
            if patch["task_id"] not in completed_patch_ids:
                continue
            review_summary = patch["review"]["summary"]
            self._memory.upsert(
                task_id=patch["task_id"],
                title=patch["title"],
                kind=patch["title"].split(":", 1)[0],
                summary=f"{review_summary}\n\nfiles: "
                + ", ".join(c["path"] for c in patch["changes"]),
            )
        self._db.mark_processed(processed)

        counts = {
            a: sum(1 for p in patches if p["action"] == a) for a in ("pr", "branch", "dry_run")
        }
        audit(
            "persist.done",
            run_id=run_id,
            processed=len(processed),
            retry=len(retry_task_ids),
            **counts,
        )
        log.info(
            "[%s] persisted: %d processed, %d retry, %d PRs, %d branches, %d dry-run",
            run_id,
            len(processed),
            len(retry_task_ids),
            counts["pr"],
            counts["branch"],
            counts["dry_run"],
        )
        return {
            **state,
            "processed_task_ids": [t["task"]["id"] for t in processed],
            "retry_task_ids": sorted(retry_task_ids),
        }

    def _dispatch(self, patch: Patch) -> str:
        """Hand the patch to the provider according to its decided action."""
        if not patch["changes"]:
            log.info("patch for %s has no changes; skipping dispatch", patch["task_id"])
            return ""

        action = patch["action"]
        commit_msg = f"{patch['title']}\n\nAutomated by codecrew."
        if action == "dry_run":
            log.info("[dry-run] patch for %s stays in workspace", patch["task_id"])
            patch.setdefault("dispatch_note", "Dry-run only; inspect the local artifacts.")
            return f"dry_run://{patch['branch']}"

        sha = self._provider.commit_to_branch(
            branch=patch["branch"],
            message=commit_msg,
            changes=patch["changes"],
        )
        log.info("pushed %s to branch %s", sha[:8], patch["branch"])

        if action == "pr":
            url = self._provider.open_pull_request(
                branch=patch["branch"],
                title=patch["title"],
                body=_build_pull_request_body(patch),
                task_id=patch["task_id"],
            )
            patch["dispatch_note"] = "Opened controlled PR after tests, review, and risk checks."
            log.info("opened PR %s", url)
            return url
        patch.setdefault("dispatch_note", "Pushed branch for personal review; no PR opened.")
        return f"branch://{patch['branch']}@{sha[:8]}"

    def _write_patch_artifact(self, run_id: str, patch: Patch) -> None:
        """Persist the full patch payload for dry-run review and debugging."""
        safe_task = re.sub(r"[^a-zA-Z0-9_.-]+", "-", patch["task_id"]).strip("-") or "task"
        base = settings().patches_dir / f"{run_id}-{safe_task}"
        diff_path = base.with_suffix(".diff")
        test_output_path = base.with_suffix(".test.txt")
        artifact_path = base.with_suffix(".json")

        patch["diff_path"] = str(diff_path)
        patch["test_output_path"] = str(test_output_path)
        patch["artifact_path"] = str(artifact_path)

        diff_path.write_text(_render_diff(patch), encoding="utf-8")
        test_output_path.write_text(
            patch["test_run"].get("output_tail", ""),
            encoding="utf-8",
        )
        artifact_path.write_text(
            json.dumps(patch, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


_SENSITIVE_PATH_TOKENS = ("secret", "token", "credential", "auth", "security")


def _apply_risk_assessment(patch: Patch) -> None:
    high: list[str] = []
    medium: list[str] = []

    if patch["review"]["verdict"] != "approve":
        high.append(f"review verdict is {patch['review']['verdict']}")
    if patch["test_run"]["exit_code"] != 0:
        high.append(f"tests exited with {patch['test_run']['exit_code']}")

    paths = [change["path"].replace("\\", "/") for change in patch["changes"]]
    sensitive = [path for path in paths if _is_sensitive_path(path)]
    if sensitive:
        high.append("sensitive file touched: " + ", ".join(sensitive[:3]))

    changed_lines = _changed_line_count(patch)
    if len(paths) > 4:
        medium.append(f"{len(paths)} files changed")
    if changed_lines > 400:
        medium.append(f"{changed_lines} changed lines")
    if not paths:
        medium.append("no file changes captured")

    if high:
        patch["risk_level"] = "high"
        patch["risk_reasons"] = high + medium
    elif medium:
        patch["risk_level"] = "medium"
        patch["risk_reasons"] = medium
    else:
        patch["risk_level"] = "low"
        patch["risk_reasons"] = []

    patch["auto_pr_allowed"] = (
        patch["risk_level"] == "low"
        and patch["review"]["verdict"] == "approve"
        and patch["test_run"]["exit_code"] == 0
    )


def _is_sensitive_path(path: str) -> bool:
    lower = path.lower()
    if lower.startswith(".github/workflows/"):
        return True
    if lower.startswith(".env") or "/.env" in lower:
        return True
    if "migration" in lower or lower.endswith((".lock", "dockerfile")):
        return True
    return any(token in lower for token in _SENSITIVE_PATH_TOKENS)


def _changed_line_count(patch: Patch) -> int:
    total = 0
    for change in patch["changes"]:
        before = change["before"].splitlines()
        after = change["after"].splitlines()
        for line in unified_diff(before, after, lineterm=""):
            if line.startswith(("+++", "---", "@@")):
                continue
            if line.startswith(("+", "-")):
                total += 1
    return total


def _render_diff(patch: Patch) -> str:
    chunks: list[str] = []
    for change in patch["changes"]:
        before = change["before"].splitlines()
        after = change["after"].splitlines()
        chunks.extend(
            unified_diff(
                before,
                after,
                fromfile=f"a/{change['path']}",
                tofile=f"b/{change['path']}",
                lineterm="",
            )
        )
    return "\n".join(chunks) + ("\n" if chunks else "")


def _auto_pr_blocked_note(patch: Patch) -> str:
    reasons = patch.get("risk_reasons", [])
    if reasons:
        return "Auto PR blocked: " + "; ".join(reasons)
    return f"Auto PR blocked: risk level is {patch.get('risk_level', 'medium')}."


def _build_pull_request_body(patch: Patch) -> str:
    files = "\n".join(f"- `{change['path']}`" for change in patch["changes"]) or "- none"
    reasons = patch.get("risk_reasons", [])
    risk_reasons = "\n".join(f"- {reason}" for reason in reasons) if reasons else "- none"
    tests = patch["test_run"]
    review = patch["review"]
    return (
        "Personal codecrew run for a repo you control.\n\n"
        "## Summary\n"
        f"{review['summary']}\n\n"
        "## Files Changed\n"
        f"{files}\n\n"
        "## Verification\n"
        f"- Command: `{tests['command']}`\n"
        f"- Exit code: `{tests['exit_code']}`\n"
        f"- Duration: `{tests['duration_seconds']:.1f}s`\n\n"
        "## Review\n"
        f"- Verdict: `{review['verdict']}`\n"
        f"- Blocking concerns: {', '.join(review['blocking_concerns']) or 'none'}\n\n"
        "## Risk\n"
        f"- Level: `{patch.get('risk_level', 'medium')}`\n"
        f"- Auto PR allowed: `{patch.get('auto_pr_allowed', False)}`\n"
        f"{risk_reasons}\n\n"
        "Generated by codecrew for personal maintenance."
    )


def _build_classifier():
    cfg = settings()
    if not cfg.openai_api_key:
        log.warning("OPENAI_API_KEY is not configured; using heuristic triage fallback")
        return _HeuristicClassifier()

    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=cfg.model,
        api_key=SecretStr(cfg.openai_api_key),
        temperature=0,
    ).with_structured_output(_TriageOutput)


class _HeuristicClassifier:
    """Small offline fallback so mock/dry-run runs can complete without LLM credentials."""

    def invoke(self, prompt: str) -> _TriageOutput:
        text = prompt.lower()
        if any(token in text for token in ("duplicate", "spam", "mainframe", "out of scope")):
            return _TriageOutput(
                kind="chore", priority="skip", reason="offline fallback: out of scope"
            )
        if any(token in text for token in ("doc", "readme", "guide", "link")):
            return _TriageOutput(
                kind="docs", priority="low", reason="offline fallback: documentation task"
            )
        if any(token in text for token in ("refactor", "cleanup", "split")):
            return _TriageOutput(
                kind="refactor", priority="medium", reason="offline fallback: refactor task"
            )
        if any(token in text for token in ("add", "feature", "--format", "support")):
            return _TriageOutput(
                kind="feature", priority="medium", reason="offline fallback: feature task"
            )
        if any(token in text for token in ("bug", "crash", "fix", "error", "broken", "cve")):
            return _TriageOutput(
                kind="bug", priority="high", reason="offline fallback: bug-like task"
            )
        return _TriageOutput(kind="chore", priority="low", reason="offline fallback: default")
