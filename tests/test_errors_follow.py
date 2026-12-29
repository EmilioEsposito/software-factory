"""Offline checks for the program that waits for what the agent decides about the errors."""

import json

import pytest

from shared import github, triage
from triggers import errors_follow

TITLE = f"{triage.TASK} (Dec 29, 04:49 UTC)"
RUN = "https://github.com/owner/repo/actions/runs/5"
ERROR = {"task": TITLE, "number": 1, "at": "2026-12-29T04:49:00+00:00"}
WORKING = ERROR | {"session": "https://session"}


@pytest.fixture
def follow(monkeypatch, tmp_path):
    """Run the program while GitHub gives these answers, one for each time that it looks."""

    def start(*moments, run=RUN, answer="The answer"):
        moments = list(moments)

        def github_says(*command):
            path = command[-1]
            if path.endswith("/runs/5"):
                return json.dumps({"status": moments[0][0]})
            entry = moments.pop(0)[1]
            body = f"<!-- state: {json.dumps({'`a`': entry})} -->"
            issue = {"title": triage.ISSUE, "number": 3, "html_url": "https://issue/3"}
            return json.dumps([issue | {"body": body}])

        def wait_for(check, minutes, every=20):
            tries = len(moments) if minutes == errors_follow.MINUTES else 1
            return next((said for _ in range(tries) if (said := check()) is not None), None)

        monkeypatch.setattr(github, "run", github_says)
        monkeypatch.setattr(github, "wait_for", wait_for)
        for name, value in {
            "GITHUB_REPOSITORY": "owner/repo",
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            "ANSWER": answer,
            "TASK": TITLE,
            "RUN": run,
        }.items():
            monkeypatch.setenv(name, value)
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        errors_follow.main()
        output = tmp_path / "output"
        return output.read_text() if output.exists() else ""

    return start


def test_it_tells_what_the_agent_decided(follow):
    said = follow(
        ("queued", ERROR),
        ("in_progress", WORKING),
        ("in_progress", WORKING | {"verdict": "wait", "why": "@one `read` failed."}),
    )
    result, start, *story, end = said.splitlines()
    assert result == "result=Decided: Wait and see"
    assert start == f"story<<{end}"
    assert "\n".join(story).split("\n\n") == [
        "Decided: Wait and see",
        "The answer",
        "- `'a'`: Wait and see. `@one 'read' failed.`",
        "What the agent says, only for the owner:\nhttps://session",
        f"The agent's run:\n{RUN}",
        "All decisions so far:\nhttps://issue/3",
    ]


@pytest.mark.parametrize(
    ("status", "says"),
    [
        ("completed", "The agent stopped before it decided"),
        ("in_progress", f"The agent is still at work after {errors_follow.MINUTES} minutes"),
    ],
)
def test_an_agent_without_a_decision(follow, status, says):
    said = follow((status, WORKING))
    assert said.startswith(f"result={says}\n") and "\nhttps://session\n" in said


def test_without_an_agent_there_is_nothing_to_wait_for(follow):
    said = follow(("completed", ERROR), run="")
    assert said.startswith("result=Nothing to decide\n")
    assert "The answer\n\nAll decisions so far:\nhttps://issue/3" in said


def test_a_check_that_failed_tells_nothing_here(follow):
    assert follow(run="", answer="") == ""
