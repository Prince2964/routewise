"""The commit a process reports (app.build_info): /health and the startup lines say which code
runs, so a process started before a merge shows up (#16)."""

import subprocess
from collections.abc import Sequence

from app.build_info import COMMIT, UNKNOWN, read_commit, read_commit_time
from tests.test_logging import log_lines


def fake_git(sha: str = "78f5d21", status: str = "", fail: BaseException | None = None):
    calls: list[list[str]] = []

    def git(args: Sequence[str]) -> str:
        calls.append(list(args))
        if fail is not None:
            raise fail
        return sha if args[0] == "rev-parse" else status

    git.calls = calls  # type: ignore[attr-defined]
    return git


def test_the_image_build_arg_wins_over_git() -> None:
    git = fake_git()
    assert read_commit({"GIT_COMMIT": "abc1234"}, git) == "abc1234"
    assert git.calls == []  # type: ignore[attr-defined]


def test_a_checkout_reports_its_short_commit() -> None:
    assert read_commit({}, fake_git("78f5d21")) == "78f5d21"
    assert read_commit({"GIT_COMMIT": "  "}, fake_git("78f5d21")) == "78f5d21"


def test_uncommitted_changes_are_marked_dirty() -> None:
    assert read_commit({}, fake_git("78f5d21", status=" M api/app/main.py")) == "78f5d21-dirty"


def test_no_git_or_no_checkout_is_unknown_not_a_crash() -> None:
    assert read_commit({}, fake_git(fail=FileNotFoundError("git"))) == UNKNOWN
    err = subprocess.CalledProcessError(128, ["git"], stderr="not a git repository")
    assert read_commit({}, fake_git(fail=err)) == UNKNOWN
    assert read_commit({}, fake_git(fail=subprocess.TimeoutExpired(["git"], 5))) == UNKNOWN
    assert read_commit({}, fake_git(sha="")) == UNKNOWN


def test_this_checkout_has_a_commit() -> None:
    # Tests run from a checkout (locally and in CI): the real git answers.
    assert COMMIT != UNKNOWN
    assert len(COMMIT.removesuffix("-dirty")) >= 7


def test_the_api_startup_line_names_the_commit(make_client, capsys) -> None:
    make_client()  # runs the lifespan
    startup = [x for x in log_lines(capsys.readouterr().out) if x["event"] == "startup"]
    assert startup and startup[0]["commit"] == COMMIT


def test_the_commit_time_comes_from_the_image_or_git() -> None:
    def git(args: Sequence[str]) -> str:
        assert list(args) == ["log", "-1", "--format=%cI"]
        return "2026-11-24T18:02:11+05:30"

    assert read_commit_time({"GIT_COMMIT_TIME": "2026-11-20T10:00:00Z"}, git) == (
        "2026-11-20T10:00:00Z"
    )
    assert read_commit_time({}, git) == "2026-11-24T18:02:11+05:30"
    assert read_commit_time({}, fake_git(fail=FileNotFoundError("git"))) is None
