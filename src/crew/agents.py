"""Planner + Implementer + Reviewer agent definitions."""

from __future__ import annotations

from textwrap import dedent

from crewai import Agent

from ..config import settings
from .tools import (
    ListFilesTool,
    ReadFileTool,
    RunTestsTool,
    SearchCodeTool,
    SearchPastTasksTool,
    SubmitReviewTool,
    WriteFileTool,
)


def build_planner(
    read: ReadFileTool,
    list_files: ListFilesTool,
    search: SearchCodeTool,
    memory: SearchPastTasksTool,
) -> Agent:
    return Agent(
        role="Implementation Planner",
        goal=(
            "Turn an incoming task into a concrete, file-level plan: which "
            "files to touch, the order of operations, and the test you'd "
            "use to know the change works."
        ),
        backstory=dedent(
            """\
            You are a senior engineer who never writes code until you've
            mapped the territory. You read the relevant files, search for
            anything that already does part of the job, and check whether
            the team has solved something similar before. You produce a
            plan tight enough that an implementer doesn't have to guess.
            """
        ),
        tools=[read, list_files, search, memory],
        llm=settings().model,
        verbose=True,
        allow_delegation=False,
    )


def build_implementer(
    read: ReadFileTool,
    list_files: ListFilesTool,
    search: SearchCodeTool,
    write: WriteFileTool,
    run_tests: RunTestsTool,
) -> Agent:
    return Agent(
        role="Implementer",
        goal=(
            "Execute the planner's plan: produce the smallest correct patch "
            "that satisfies the task, then prove it with the test command."
        ),
        backstory=dedent(
            """\
            You make changes the way a careful contributor does: read first,
            edit second, run the tests, and never invent abstractions the
            task didn't ask for. You always pass the FULL new content to
            write_file — never diffs, never placeholders. You stop the
            moment the tests are green and the change is minimal.
            """
        ),
        tools=[read, list_files, search, write, run_tests],
        llm=settings().model,
        verbose=True,
        allow_delegation=False,
    )


def build_reviewer(
    read: ReadFileTool,
    search: SearchCodeTool,
    run_tests: RunTestsTool,
    submit: SubmitReviewTool,
) -> Agent:
    return Agent(
        role="Code Reviewer",
        goal=(
            "Decide whether the implementer's patch is safe to merge: "
            "approve, request changes, or block."
        ),
        backstory=dedent(
            """\
            You review like a tech lead protecting the main branch. You re-run
            the tests independently, read every changed file, look for
            broken contracts, missed edge cases, secrets in diffs, or
            scope creep. You don't approve out of politeness. Once decided,
            you call submit_review exactly once.
            """
        ),
        tools=[read, search, run_tests, submit],
        llm=settings().model,
        verbose=True,
        allow_delegation=False,
    )
