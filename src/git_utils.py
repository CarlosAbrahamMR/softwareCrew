"""Small git helpers shared by CLI-oriented flows."""

from __future__ import annotations

import subprocess
from pathlib import Path


def git_ok(cwd: Path, *args: str) -> bool:
    return git_output(cwd, *args, check=False) != ""


def git_output(cwd: Path, *args: str, check: bool = False) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=check,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout
