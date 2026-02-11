"""Command-line entry point."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.syntax import Syntax
from rich.table import Table

from .apply import apply_patch_artifact
from .config import settings
from .demo import create_demo_run
from .doctor import collect_doctor_rows, doctor_recommendations
from .logging_setup import setup_logging
from .providers import ProviderError, build_provider
from .state import CodecrewState, DispatchAction
from .storage import Database, TaskMemory

app = typer.Typer(add_completion=False, no_args_is_help=True)
console = Console()


@app.callback()
def _main(log_level: str = typer.Option("INFO", "--log-level", "-l")) -> None:
    setup_logging(log_level)


@app.command()
def once() -> None:
    """Run a single fetch -> triage -> work -> persist pass."""
    from .graph import build_app

    cfg = settings()
    console.rule(
        f"[bold cyan]codecrew once[/]  provider={cfg.provider} "
        f"dry_run={cfg.dry_run} auto_open_pr={cfg.auto_open_pr}"
    )
    graph = build_app()
    final = graph.invoke({})
    _print_run_summary(final)


@app.command()
def run(
    interval: int = typer.Option(
        None, help="Seconds between runs (defaults to POLL_INTERVAL_SECONDS)."
    ),
) -> None:
    """Loop forever: poll, process, sleep, repeat."""
    from .graph import build_app

    cfg = settings()
    delay = interval or cfg.poll_interval_seconds
    console.rule(f"[bold cyan]codecrew run[/]  every {delay}s  provider={cfg.provider}")
    graph = build_app()
    try:
        while True:
            final = graph.invoke({})
            _print_run_summary(final)
            console.log(f"sleeping {delay}s")
            time.sleep(delay)
    except KeyboardInterrupt:
        console.print("\n[yellow]stopped[/]")


@app.command()
def seed(
    path: Path = typer.Option(
        None,
        help="JSONL file to ingest. Defaults to fixtures/past_tasks.jsonl.",
    ),
) -> None:
    """Populate the RAG memory store with previously completed tasks."""
    cfg = settings()
    target = path or (cfg.fixtures_dir / "past_tasks.jsonl")
    mem = TaskMemory(cfg.memory_path)
    n = mem.load_jsonl(target)
    console.print(f"[green]ingested {n} task(s)[/] from {target}")


@app.command()
def demo() -> None:
    """Create a local personal-use demo patch with no GitHub or OpenAI calls."""
    final, patch_id = create_demo_run()
    _print_run_summary(final)
    if patch_id is not None:
        console.print(
            f"[green]demo patch ready:[/] inspect it with "
            f"[bold]python -m src.cli inspect {patch_id}[/]"
        )


@app.command()
def issue(
    task_id: str = typer.Argument(..., help="Provider task id, e.g. a GitHub issue number."),
    mode: str = typer.Option(
        "dry-run",
        "--mode",
        "-m",
        help="Dispatch mode: dry-run, branch, or pr.",
    ),
) -> None:
    """Work one specific task instead of polling the full queue."""
    from .nodes import Nodes

    action = _mode_to_action(mode)
    cfg = settings()
    provider = build_provider()
    db = Database(cfg.db_path)
    memory = TaskMemory(cfg.memory_path)
    nodes = Nodes(provider=provider, db=db, memory=memory)

    console.rule(f"[bold cyan]codecrew issue[/]  task={task_id} mode={mode}")
    try:
        task = provider.fetch_task(task_id)
    except ProviderError as exc:
        console.print(f"[red]provider error:[/] {exc}")
        raise typer.Exit(1) from exc

    state: CodecrewState = {"run_id": uuid.uuid4().hex[:8], "tasks": [task]}
    state = nodes.triage(state)
    if Nodes.has_actionable(state) == "work":
        state = nodes.work(state)
        for patch in state.get("patches", []) or []:
            patch["action"] = action
    final = nodes.persist(state)
    _print_run_summary(final)


@app.command()
def doctor() -> None:
    """Validate local configuration before letting the crew touch a repo."""
    rows = collect_doctor_rows(build_provider)

    t = Table(title="codecrew doctor")
    t.add_column("check")
    t.add_column("status")
    t.add_column("detail")
    for metric, status, detail in rows:
        style = {"ok": "green", "warn": "yellow", "fail": "red"}[status]
        t.add_row(metric, f"[{style}]{status}[/]", detail)
    console.print(t)

    failures = [metric for metric, status, _ in rows if status == "fail"]
    warnings = [metric for metric, status, _ in rows if status == "warn"]
    if failures:
        console.print(
            f"[red]not ready[/]: fix {len(failures)} blocking check(s) before running "
            "`issue`, `once`, or `run` against a personal repo."
        )
    elif warnings:
        console.print(
            f"[yellow]usable with caution[/]: {len(warnings)} warning(s). "
            "Prefer `demo`, `issue --mode dry-run`, or `AUTO_OPEN_PR=false` first."
        )
    else:
        console.print("[green]ready[/]: safe personal-use defaults look good.")

    recommendations = doctor_recommendations(rows)
    if recommendations:
        console.print("\n[bold]Next steps[/]")
        for item in recommendations:
            console.print(f"- {item}")

    if failures:
        raise typer.Exit(1)


_ACTION_STYLE = {"pr": "green", "branch": "yellow", "dry_run": "cyan"}
_VERDICT_STYLE = {"approve": "green", "changes_requested": "yellow", "blocked": "red"}
_RISK_STYLE = {"low": "green", "medium": "yellow", "high": "red"}
_MODE_ACTIONS: dict[str, DispatchAction] = {
    "dry-run": "dry_run",
    "dry_run": "dry_run",
    "branch": "branch",
    "pr": "pr",
}


@app.command()
def history(limit: int = typer.Option(10, "--limit", "-n")) -> None:
    """Show recent patches the crew produced."""
    cfg = settings()
    db = Database(cfg.db_path)
    rows = db.recent_patches(limit=limit)
    if not rows:
        console.print("[yellow]no patches yet[/]")
        return

    t = Table(title=f"Recent patches (last {len(rows)})")
    t.add_column("id", justify="right")
    t.add_column("when")
    t.add_column("task")
    t.add_column("title")
    t.add_column("files", justify="right")
    t.add_column("tests", justify="right")
    t.add_column("review")
    t.add_column("risk")
    t.add_column("action")
    for r in rows:
        verdict = r.get("review_verdict", "blocked")
        action = r.get("action", "dry_run")
        risk = r.get("risk_level", "medium")
        tests = r.get("test_exit_code", -1)
        t.add_row(
            str(r["id"]),
            r["created_at"][:19],
            r["task_id"],
            r["title"][:50],
            str(r["file_count"]),
            "[green]ok[/]" if tests == 0 else f"[red]{tests}[/]",
            f"[{_VERDICT_STYLE.get(verdict, 'white')}]{verdict}[/]",
            f"[{_RISK_STYLE.get(risk, 'white')}]{risk}[/]",
            f"[{_ACTION_STYLE.get(action, 'white')}]{action}[/]",
        )
    console.print(t)


@app.command()
def inspect(identifier: str) -> None:
    """Inspect one patch by numeric patch id or run id."""
    cfg = settings()
    row = Database(cfg.db_path).find_patch(identifier)
    if row is None:
        console.print(f"[red]patch not found:[/] {identifier}")
        raise typer.Exit(1)

    files = json.loads(row.get("files_changed") or "[]")
    risk_reasons = json.loads(row.get("risk_reasons") or "[]")
    t = Table(title=f"Patch {row['id']} ({row['run_id']})")
    t.add_column("metric")
    t.add_column("value")
    t.add_row("task", row["task_id"])
    t.add_row("title", row["title"])
    t.add_row("branch", row["branch"])
    t.add_row("action", row["action"])
    t.add_row("provider_ref", row["provider_ref"] or "-")
    t.add_row("tests", "ok" if row["test_exit_code"] == 0 else str(row["test_exit_code"]))
    t.add_row("review", row["review_verdict"])
    t.add_row("risk", row["risk_level"])
    t.add_row("auto_pr_allowed", str(bool(row["auto_pr_allowed"])))
    t.add_row("used_worktree", str(bool(row.get("used_worktree", False))))
    t.add_row("workspace_path", row.get("workspace_path") or "-")
    t.add_row("dispatch_note", row.get("dispatch_note") or "-")
    t.add_row("files", ", ".join(files) if files else "-")
    t.add_row("risk_reasons", "; ".join(risk_reasons) if risk_reasons else "-")
    console.print(t)

    diff_path = Path(row.get("diff_path") or "")
    if diff_path.exists():
        console.print(Syntax(diff_path.read_text(encoding="utf-8"), "diff", word_wrap=True))
    else:
        console.print("[yellow]no diff artifact found[/]")


@app.command(name="apply")
def apply_command(
    identifier: str = typer.Argument(..., help="Patch id or run id to apply."),
    force: bool = typer.Option(False, "--force", help="Overwrite files even if their content changed."),
    check: bool = typer.Option(False, "--check", help="Validate whether the patch can apply."),
) -> None:
    """Apply an inspected patch artifact to WORKSPACE_DIR."""
    result = apply_patch_artifact(identifier, force=force, check=check)
    if result.errors:
        console.print("[red]apply failed[/]")
        for error in result.errors:
            console.print(f"- {error}")
        raise typer.Exit(1)

    if check:
        console.print(f"[green]patch can apply[/] ({len(result.skipped)} file(s) checked)")
        return

    console.print(f"[green]applied patch[/] ({len(result.applied)} file(s))")
    for path in result.applied:
        console.print(f"- {path}")


@app.command()
def status() -> None:
    """Quick health snapshot."""
    cfg = settings()
    db = Database(cfg.db_path)
    mem = TaskMemory(cfg.memory_path)
    provider_name: str = cfg.provider
    provider_status = "ok"
    try:
        provider = build_provider()
        provider_name = provider.name
    except ProviderError as exc:
        provider_status = f"unavailable: {exc}"
    except Exception as exc:
        provider_status = f"error: {type(exc).__name__}: {exc}"
    counts = db.counts_by_action()

    t = Table(title="codecrew status")
    t.add_column("metric")
    t.add_column("value", justify="right")
    t.add_row("provider", provider_name)
    t.add_row("provider_status", provider_status)
    t.add_row("dry_run", str(cfg.dry_run))
    t.add_row("auto_open_pr", str(cfg.auto_open_pr))
    t.add_row("auto_open_pr_min_priority", cfg.auto_open_pr_min_priority)
    t.add_row("require_passing_review", str(cfg.require_passing_review))
    t.add_row("use_worktree", str(cfg.use_worktree))
    t.add_row("model", cfg.model)
    t.add_row("openai_api_key_configured", str(bool(cfg.openai_api_key)))
    t.add_row("test_command", cfg.test_command)
    t.add_row("workspace", str(cfg.workspace_dir))
    t.add_row("workspace_exists", str(cfg.workspace_dir.exists()))
    t.add_row("processed tasks", str(len(db.processed_ids())))
    t.add_row("PRs opened", str(counts.get("pr", 0)))
    t.add_row("branches pushed", str(counts.get("branch", 0)))
    t.add_row("dry-run patches", str(counts.get("dry_run", 0)))
    t.add_row("memory entries", str(mem.count()))
    console.print(t)


def _mode_to_action(mode: str) -> DispatchAction:
    action = _MODE_ACTIONS.get(mode.lower())
    if action is None:
        console.print("[red]invalid mode:[/] use dry-run, branch, or pr")
        raise typer.Exit(2)
    return action


def _print_run_summary(state: Mapping[str, Any]) -> None:
    patches = state.get("patches", []) or []
    triaged = state.get("triaged", []) or []
    retry = state.get("retry_task_ids", []) or []
    run_id = state.get("run_id", "-")
    pr = sum(1 for p in patches if p["action"] == "pr")
    branch = sum(1 for p in patches if p["action"] == "branch")
    dryrun = sum(1 for p in patches if p["action"] == "dry_run")
    console.print(
        f"[dim]run {run_id}:[/] {len(triaged)} triaged, "
        f"[green]{pr} PR(s)[/], [yellow]{branch} branch push(es)[/]"
        + (f", [cyan]{dryrun} dry-run[/]" if dryrun else "")
        + (f", [red]{len(retry)} retry pending[/]" if retry else "")
    )


if __name__ == "__main__":
    app()
