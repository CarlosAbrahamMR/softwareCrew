# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-02-11

Project renamed from **emailcrew** to **codecrew**. The architecture
spine is preserved (provider abstraction, structured triage, per-task
crew, RAG memory, dispatch policy, audit storage) but the domain pivots
from email triage to autonomous software work on GitHub issues.

### Added
- `TaskProvider` protocol with a GitHub implementation (PyGithub) and a
  fixture-backed mock used by the test suite.
- Three-agent crew per task: **Planner → Implementer → Reviewer**, run
  sequentially.
- New tools wired into the agents: `read_file`, `list_files`,
  `search_code`, `write_file`, `run_tests`, `search_past_tasks`,
  `submit_review`. All workspace I/O is constrained to
  `WORKSPACE_DIR` via a single `safe_path` helper.
- `WorkingPatch` and `WorkingReview` accumulators capture file changes
  and the structured review verdict.
- `dispatch.decide(priority, review)` resolves a patch's destination
  among `pr`, `branch`, and `dry_run`.
- Safety controls: `AUTO_OPEN_PR`, `AUTO_OPEN_PR_MIN_PRIORITY`,
  `REQUIRE_PASSING_REVIEW`.
- SQLite tables `processed_tasks` and `patches`; the latter records
  review verdict, test exit code, dispatch action, and provider ref.
- Typer CLI commands unchanged in shape but surfaced new metrics
  (PRs opened, branches pushed, dry-run patches).
- Pytest suite covering provider, storage, memory, dispatch policy,
  routing, and workspace primitives.

### Changed
- `EmailProvider`, `ThreadMemory`, and Gmail-specific code removed in
  favour of the GitHub flow.
- README rewritten around the software-team metaphor.
- Docker image installs `git`, mounts a workspace volume, and runs as a
  non-root user.

## [0.2.0] - 2026-02-11

### Added
- `EmailProvider.send_email` and a Gmail implementation that uses
  `GmailSendMessage` (requires the `gmail.send` OAuth scope).
- `dispatch.decide(priority)` — single source of truth for sent vs.
  draft vs. dry-run routing; consulted by both the writer's tool and
  the persist node so labels never diverge from the action taken.
- `AUTO_SEND` and `AUTO_SEND_MIN_PRIORITY` env-var safety controls.
- `SendEmailTool` replaces `CreateDraftTool`; the agent always calls
  the same tool and the system decides whether it sends or drafts.
- `status` and `provider_ref` columns on the `drafts` table, with an
  idempotent migration for older SQLite files.
- `Database.counts_by_status` plus `cli history` and `cli status`
  surfacing send/draft/dry-run counts.
- `data/sent.jsonl` for dry-run sent-email previews (separate from
  `data/drafts.jsonl`).
- Test coverage for the dispatch policy and the new send path.

### Changed
- README documents the send-vs-draft policy and the required Gmail
  scope.
- Writer agent prompt now talks about delivering a reply rather than
  saving a draft; the dispatch decision is explicitly out of scope for
  the LLM.

## [0.1.0] - 2026-02-11

### Added
- Initial release as **emailcrew**: LangGraph + CrewAI scaffolding for
  multi-agent email triage with RAG memory over past threads. Replaced
  by codecrew in v0.3.0.

[Unreleased]: https://github.com/CarlosAbrahamMR/codecrew/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/CarlosAbrahamMR/codecrew/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/CarlosAbrahamMR/codecrew/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/CarlosAbrahamMR/codecrew/releases/tag/v0.1.0
