# codecrew

Personal AI maintenance assistant for repos you control. This project is
aimed at personal use: small bugs, docs, tests, dry-run artifacts,
branches, and controlled PRs you can inspect.

[![CI](https://github.com/CarlosAbrahamMR/codecrew/actions/workflows/ci.yml/badge.svg)](https://github.com/CarlosAbrahamMR/codecrew/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

An autonomous software team. **CrewAI** runs three agents per task —
Planner, Implementer, Reviewer — **LangGraph** orchestrates the polling
loop over an issue tracker, and a small **RAG memory** over previously
completed tasks keeps decisions consistent with what the team has
already done.

codecrew helps with GitHub issues from repos you control, classifies them, writes a patch,
runs the project's test suite to verify it, has a separate reviewer
agent grade the result, and then either opens a PR or pushes the
branch for a human to take over — controlled by an `AUTO_OPEN_PR`
policy.

## Recommended personal workflow

Start with the local demo before pointing codecrew at one of your repos:

```bash
python -m src.cli demo
python -m src.cli history
python -m src.cli inspect 1
python -m src.cli apply 1 --check
```

Once the demo looks right, configure your personal repo and keep the
first real task in dry-run mode:

```bash
cp .env.example .env
git clone https://github.com/<owner>/<repo>.git ./workspace
python -m src.cli doctor
python -m src.cli issue 42 --mode dry-run
python -m src.cli inspect <patch_id>
python -m src.cli apply <patch_id> --check
python -m src.cli apply <patch_id>
```

Only use `--mode branch` or `--mode pr` after dry-runs are producing
small, understandable patches. `AUTO_OPEN_PR=false` is the recommended
personal default until you trust the repo-specific behavior.

## Flow

```
  fetch_tasks ──► triage ──► work ──► dispatch ──► persist
                    │           │
                    │           └──► Planner ─► Implementer ─► Reviewer
                    │
                    └─── skip ──────────────────────────────────────┐
                                                                    │
                                ┌───────────────────────────────────┘
                                ▼
                       ┌────────────────────┐
                       │  decide(priority,  │
                       │         review)    │
                       └─────────┬──────────┘
                                 │
              ┌──────────────────┼──────────────────┐
              ▼                  ▼                  ▼
          dry_run             branch                pr
          (patch              (commit +             (commit +
           stays in            push, no             push +
           workspace)          PR)                  open PR)
```

- `fetch_tasks` — poll the provider for open issues, dedupe against SQLite
- `triage` — one structured LLM call per task → `{kind, priority, reason}`
- `work` — per-task crew: Planner → Implementer → Reviewer
- `dispatch` — `dispatch.decide(priority, review)` picks the destination
- `persist` — write patch metadata, verdict, test result and provider ref
  to SQLite; upsert the resolved task into RAG memory

## The crew

| Agent | Tools | What it does |
|-------|-------|--------------|
| Planner | `read_file`, `list_files`, `search_code`, `search_past_tasks` | Maps the relevant code, checks prior art, writes a file-level plan. |
| Implementer | `read_file`, `list_files`, `search_code`, `write_file`, `run_tests` | Executes the plan, writes patches, runs the test suite until green. |
| Reviewer | `read_file`, `search_code`, `run_tests`, `submit_review` | Re-runs tests independently, reads every changed file, returns a structured verdict: `approve` / `changes_requested` / `blocked`. |

All workspace I/O is confined to `WORKSPACE_DIR` via a single
`safe_path` helper — agents cannot read or write outside the configured
checkout.

## PR vs branch

Three env vars decide what happens to a finished patch:

| `DRY_RUN` | `AUTO_OPEN_PR` | Review verdict | Result |
|-----------|----------------|----------------|--------|
| `true`    | any            | any            | Patch stays in workspace; recorded with `action=dry_run`. |
| `false`   | `false`        | any            | Commit pushed to `codecrew/<kind>/<task>` branch. No PR. |
| `false`   | `true`         | `approve` and priority ≥ `AUTO_OPEN_PR_MIN_PRIORITY` | PR opened against the default branch, linking the issue. |
| `false`   | `true`         | not `approve`  | Branch pushed; PR opening blocked by `REQUIRE_PASSING_REVIEW`. |

The recommended personal defaults (`DRY_RUN=true`, `AUTO_OPEN_PR=false`,
`REQUIRE_PASSING_REVIEW=true`) keep you in control. Flip `DRY_RUN=false`
or use `issue --mode branch/pr` only after dry-runs look right on that
repo.

## Design notes

- **Provider abstraction** (`src/providers/`). GitHub behind a `Protocol`
  so the rest of the system never touches PyGithub directly. Swapping
  to GitLab / Linear / Jira is one new class.
- **Triage as structured output**, not a full agent loop —
  `ChatOpenAI.with_structured_output` returns `{kind, priority, reason}`
  in one call instead of spinning a tool-using agent for what is a
  classification job.
- **Per-task crew.** Each task gets its own Planner/Implementer/Reviewer
  trio, so a bad classification on one doesn't poison the work on the
  rest.
- **`dispatch.decide` is the single source of truth.** Persistence,
  CLI counters, and audit log all consult the same function — the
  label in the database always matches the action that hit GitHub.
- **Logic vs. tool wrapper split.** Tool primitives live in
  `src/crew/workspace.py` as plain functions; `src/crew/tools.py`
  exports thin `BaseTool` adapters. Tests cover the primitives without
  pulling in crewai.
- **RAG over completed tasks** (`src/storage/memory.py`). Hand-rolled
  on SQLite + numpy cosine. Small corpus, small footprint, easy to
  inspect. Search degrades to `[]` if no embedding API key is set so
  the crew degrades gracefully rather than crashing.
- **SQLite for dedup + audit.** Durable across restarts. The `patches`
  table records review verdict, test exit code, dispatch action, and
  the provider reference (PR URL or commit SHA).
- **Retry-safe processing.** A task is only deduped after it is skipped
  intentionally or after a non-empty patch is dispatched/persisted. Agent
  failures, empty patches, and provider dispatch errors stay retryable.
- **Patch artifacts.** Every produced patch is written as JSON under
  `data/patches/`, including dry-runs and failed dispatch attempts, so a
  human can inspect exactly what the agents tried to do.
- **Workspace cleanup in live mode.** In non-dry-run mode the local
  workspace is restored after each task, preventing one issue's generated
  edits from leaking into the next issue's planning context.

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env             # fill in OPENAI_API_KEY, GITHUB_TOKEN, GITHUB_REPO
git clone https://github.com/<owner>/<repo>.git ./workspace
python -m src.cli seed           # load fixtures/past_tasks.jsonl into RAG
python -m src.cli demo           # create a local demo patch with no external services
python -m src.cli doctor         # check personal repo config and safety settings
python -m src.cli issue 42       # work one issue in dry-run mode
python -m src.cli apply 1 --check # check whether a dry-run patch can apply
python -m src.cli apply 1        # apply an inspected patch locally
python -m src.cli once           # single pass: fetch + triage + work
python -m src.cli run            # loop forever
python -m src.cli history        # recent patches (sent / branch / dry-run)
python -m src.cli inspect 1      # inspect a patch artifact and diff
python -m src.cli status         # health snapshot
```

GitHub mode requires a token with the `repo` scope (or `public_repo`
for open-source repos) plus `GITHUB_REPO=owner/name` in `.env`.

## Deployment

### Docker

```bash
docker compose up -d --build
docker compose logs -f codecrew
```

`docker-compose.yml` mounts `./data` for SQLite + audit log persistence
and `./workspace` for the working copy the agents read and write. The
container's `HEALTHCHECK` runs `python -m src.cli status` every minute.

### systemd

```ini
# /etc/systemd/system/codecrew.service
[Unit]
Description=codecrew
After=network-online.target

[Service]
WorkingDirectory=/opt/codecrew
EnvironmentFile=/opt/codecrew/.env
ExecStart=/opt/codecrew/.venv/bin/python -m src.cli run
Restart=always
RestartSec=10
User=codecrew

[Install]
WantedBy=multi-user.target
```

## Layout

```
src/
  config.py          pydantic-settings, single source of runtime config
  state.py           TypedDicts for the LangGraph state
  graph.py           compiles the LangGraph app
  nodes.py           fetch_tasks / triage / work / persist
  dispatch.py        decides pr vs. branch vs. dry_run
  cli.py             typer CLI
  providers/         TaskProvider Protocol + GitHub implementation
  crew/
    workspace.py     workspace primitives (file I/O, run_tests)
    tools.py         BaseTool wrappers
    agents.py        Planner + Implementer + Reviewer
    tasks.py         per-agent task descriptions
    crew.py          assembles the crew per task
  storage/           SQLite + RAG memory + JSONL audit log
tests/               pytest, runs without crewai or PyGithub
fixtures/            sample issues + past-task RAG seed
workspace/           gitignored; the checkout the agents work in
```

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). TL;DR:

```bash
pip install -e ".[dev]"
pre-commit install
pytest
```

## License

[MIT](LICENSE).
