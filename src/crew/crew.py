"""Per-task code crew (Planner -> Implementer -> Reviewer, run sequentially)."""

from __future__ import annotations

import re

from crewai import Crew, Process

from ..config import settings
from ..dispatch import decide
from ..state import Patch, TriagedTask
from ..storage.memory import TaskMemory
from .agents import build_implementer, build_planner, build_reviewer
from .tasks import implementation_task, planning_task, review_task
from .tools import (
    ListFilesTool,
    ReadFileTool,
    RunTestsTool,
    SearchCodeTool,
    SearchPastTasksTool,
    SubmitReviewTool,
    WriteFileTool,
)
from .workspace import WorkingPatch, WorkingReview, task_workspace


class CodeCrew:
    def __init__(self, memory: TaskMemory) -> None:
        self._memory = memory

    def work_on(self, triaged: TriagedTask) -> Patch:
        cfg = settings()
        task = triaged["task"]
        priority = triaged["priority"]
        branch = _branch_name(task["id"], triaged["kind"])

        with task_workspace(task["id"]) as workspace_session:
            patch_state = WorkingPatch(task_id=task["id"], workspace=workspace_session.path)
            review_state = WorkingReview()

            read = ReadFileTool()
            list_files = ListFilesTool()
            search = SearchCodeTool()
            write = WriteFileTool(patch_state)
            run_tests = RunTestsTool()
            past_tasks = SearchPastTasksTool(self._memory)
            submit = SubmitReviewTool(review_state)

            planner = build_planner(read, list_files, search, past_tasks)
            implementer = build_implementer(read, list_files, search, write, run_tests)
            reviewer = build_reviewer(read, search, run_tests, submit)

            crew = Crew(
                agents=[planner, implementer, reviewer],
                tasks=[
                    planning_task(planner, triaged),
                    implementation_task(implementer, triaged),
                    review_task(reviewer, triaged),
                ],
                process=Process.sequential,
                verbose=True,
            )
            try:
                result = crew.kickoff()

                review = review_state.to_review()
                action = decide(priority, review)
                return Patch(
                    task_id=task["id"],
                    branch=branch,
                    title=f"{triaged['kind']}: {task['title']}",
                    body=str(result),
                    changes=patch_state.to_file_changes(),
                    test_run=run_tests.latest(),
                    review=review,
                    action=action,
                    provider_ref="",
                    workspace_path=str(workspace_session.path),
                    used_worktree=workspace_session.used_worktree,
                )
            finally:
                if not cfg.dry_run and not workspace_session.used_worktree:
                    patch_state.restore()


def _branch_name(task_id: str, kind: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", task_id.lower()).strip("-") or "task"
    return f"codecrew/{kind}/{slug}"
