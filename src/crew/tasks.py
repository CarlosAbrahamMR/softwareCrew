from __future__ import annotations

from textwrap import dedent

from crewai import Agent, Task

from ..state import TriagedTask


def planning_task(agent: Agent, triaged: TriagedTask) -> Task:
    t = triaged["task"]
    return Task(
        description=dedent(
            f"""\
            Produce a file-level implementation plan for the following task.

            Task under review:
              id:       {t["id"]}  (#{t["number"]})
              title:    {t["title"]}
              labels:   {", ".join(t["labels"]) or "(none)"}
              author:   {t["author"]}
              kind:     {triaged["kind"]}
              priority: {triaged["priority"]}  (rationale: {triaged["reason"]})

            Body:
            ---
            {t["body"]}
            ---

            Steps, in order:
              1. Use `list_files` and `search_code` to find the relevant
                 modules. Use `read_file` on the ones you need to see in full.
              2. Use `search_past_tasks` to check whether the team has
                 already solved (or rejected) something similar.
              3. Produce the plan: files to touch, what each change does,
                 and which test command/case proves it works.

            Do NOT write code yet. Hand the implementer enough that the
            patch is mostly mechanical from here.
            """
        ),
        expected_output=(
            "A markdown plan with sections: Goal, Files to change "
            "(bullet list with one-line rationale per file), Prior art "
            "(from search_past_tasks if relevant), Verification (the test "
            "you'd run)."
        ),
        agent=agent,
    )


def implementation_task(agent: Agent, triaged: TriagedTask) -> Task:
    return Task(
        description=dedent(
            f"""\
            Execute the planner's plan for task {triaged["task"]["id"]}.

            Constraints:
              - Make only the changes the plan calls for. No drive-by
                refactors, no surprise dependencies.
              - For each file you change, call `write_file` with the FULL
                new contents. Never write partial diffs.
              - After all edits, call `run_tests`. If it fails, fix the
                problem and run again. Do not stop until it passes or you
                can prove the failure is pre-existing.
              - If you discover the plan is wrong (e.g. a file doesn't
                exist where expected), adapt and explain in your final
                answer.

            Your final answer is a short summary: files touched, what each
            change does, and the test exit code.
            """
        ),
        expected_output=(
            "A markdown summary of the patch with sections: Files changed, "
            "Summary of edits, Test result."
        ),
        agent=agent,
    )


def review_task(agent: Agent, triaged: TriagedTask) -> Task:
    return Task(
        description=dedent(
            f"""\
            Review the implementer's patch for task {triaged["task"]["id"]}.

            Steps:
              1. Use `read_file` on every file the implementer touched.
                 Look for: broken contracts, missed edge cases, secrets,
                 scope creep, unsafe shortcuts.
              2. Use `search_code` to check that the change doesn't
                 contradict patterns elsewhere in the codebase.
              3. Re-run `run_tests` independently. A green local run on
                 the implementer's side is not enough on its own.
              4. Call `submit_review` exactly once with your verdict.

            Approve only if you would merge this PR yourself. Otherwise
            request changes or block. Be specific about what to fix.
            """
        ),
        expected_output=(
            "A one-paragraph review note. The structured verdict goes "
            "through the submit_review tool, not through this text."
        ),
        agent=agent,
    )
