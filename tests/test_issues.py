"""Offline checks for the program that gives an issue to the factory's agents."""

import json

import pytest

from shared import github
from shared.settings import SETTINGS
from triggers import issues


@pytest.fixture
def label(tmp_path, monkeypatch):
    """Put the label on an issue, and return the commands that this led to."""

    def add(author=SETTINGS.owner, sender=SETTINGS.owner, body="Make it blue.", on="true"):
        issue = {"number": 7, "title": "A blue door", "body": body, "user": {"login": author}}
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"issue": issue, "sender": {"login": sender}}))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
        monkeypatch.setenv("GITHUB_REPOSITORY", "octocat/example")
        monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
        monkeypatch.setenv("AGENT_IS_ON", on)
        monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
        commands = []
        monkeypatch.setattr(github, "run", lambda *command: commands.append(command) or "")
        issues.main()
        return commands

    return add


def test_the_owners_issue_becomes_a_task(label, tmp_path):
    start, comment, removal = label()
    assert start[:4] == ("gh", "workflow", "run", "factory-agent-task.yml")
    assert "title=A blue door" in start
    assert (tmp_path / "output").read_text().startswith("result=Started the agent on issue #7\n")
    task = next(word for word in start if word.startswith("task="))
    assert task.startswith("task=Make it blue.\n") and "`Closes #7`" in task
    assert comment[2] == "repos/octocat/example/issues/7/comments"
    assert comment[-1].startswith("body=The agents have this now.")
    assert "“Factory needs help: …”" in comment[-1]
    # Otherwise the owner could not start it again.
    assert removal[2:] == ("-X", "DELETE", "repos/octocat/example/issues/7/labels/factory")


def test_an_issue_without_a_text_has_its_title(label):
    start, *_ = label(body=None)
    assert any(word.startswith("task=A blue door\n") for word in start)


def test_a_text_with_braces_stays_as_it_is(label):
    start, *_ = label(body="Send {number} and {}")
    assert any(word.startswith("task=Send {number} and {}\n") for word in start)


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ({"author": "a-stranger"}, "only issues that octocat wrote"),
        ({"sender": "a-helper"}, "Only octocat can give"),
        ({"body": "x" * 50_001}, "too long"),
        ({"on": "false"}, "are off"),
    ],
)
def test_anything_else_gets_an_answer_and_starts_nothing(label, tmp_path, given, why):
    comment, removal = label(**given)
    assert comment[2].endswith("/7/comments") and why in comment[-1]
    assert "DELETE" in removal
    told = (tmp_path / "output").read_text()
    assert told.startswith("result=No agent started for issue #7\n") and why in told
