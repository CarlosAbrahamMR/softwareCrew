# Contributing

## Dev setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pre-commit install
```

## Before opening a PR

```bash
ruff check .
ruff format --check .
mypy src
pytest
```

All of the above run in CI on every push. Pre-commit handles formatting
and lint on `git commit`.

## Project layout

See [README.md](README.md#layout) for the directory tree.

## Adding a new task provider

Implement the `TaskProvider` protocol in `src/providers/base.py`:

```python
class MyProvider:
    name = "myprovider"

    def list_open_tasks(self, limit: int = 25) -> list[Task]: ...
    def fetch_task(self, task_id: str) -> Task: ...
    def comment_on_task(self, task_id: str, body: str) -> str: ...
    def commit_to_branch(self, branch, message, changes) -> str: ...
    def open_pull_request(self, branch, title, body, task_id) -> str: ...
```

Register it in `src/providers/factory.py` and add the literal to the
`Settings.provider` enum in `src/config.py`.

## Adding a new agent tool

Logic goes in `src/crew/workspace.py` as a plain function (so tests can
exercise it without crewai). Then add a thin `BaseTool` wrapper in
`src/crew/tools.py` and wire it into the relevant agent in
`src/crew/agents.py`.
