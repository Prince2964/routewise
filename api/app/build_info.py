"""Which code this process runs: the git commit, for /health and the startup log lines.

A process that was started before a merge keeps running the old code. The commit it reports
says so (#16: an API started before the delivery-code PR never queued codes, and nothing
showed it). It is read once, when the process starts, never per request.

Sources, first that answers: `GIT_COMMIT` (the Docker image sets it at build time), then
`git` in this checkout (with `-dirty` when tracked files have uncommitted changes), else
"unknown".
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

UNKNOWN = "unknown"
_HERE = Path(__file__).resolve().parent

Runner = Callable[[Sequence[str]], str]


def _git(args: Sequence[str]) -> str:
    return subprocess.run(
        ["git", "-C", str(_HERE), *args],
        capture_output=True, text=True, timeout=5, check=True,
    ).stdout.strip()  # fmt: skip


def read_commit(env: dict[str, str] | os._Environ[str] = os.environ, git: Runner = _git) -> str:
    if from_env := env.get("GIT_COMMIT", "").strip():
        return from_env
    try:
        sha = git(["rev-parse", "--short=7", "HEAD"])
        if not sha:
            return UNKNOWN
        dirty = git(["status", "--porcelain", "--untracked-files=no"])
    except (OSError, subprocess.SubprocessError):  # no git, not a checkout, or too slow
        return UNKNOWN
    return f"{sha}-dirty" if dirty else sha


COMMIT = read_commit()
