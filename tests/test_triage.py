"""Offline checks for the issue that keeps what the agents decided about each error."""

import json

import pytest

from shared import github, triage
from triggers import errors as job

LIST = '[{"error": 1, "verdict": "fixed", "reason": "It lost\\n work."}]'


@pytest.fixture
def hub(monkeypatch):
    """GitHub with this one issue."""

    def run(*command):
        fields = dict(
            word.split("=", 1) for word in command if word.startswith(("title=", "body="))
        )
        if fields:
            run.issue = {"number": 3, "html_url": "https://issue/3", **run.issue, **fields}
            return json.dumps(run.issue)
        return json.dumps([run.issue] if run.issue else [])

    run.issue = {}
    monkeypatch.setattr(github, "run", run)
    monkeypatch.setattr(github, "wait_for", lambda check, **kwargs: check())
    return run


def error(name):
    return job.Error(name, [], "01a2" * 8, None, 4, "2026-12-22T09:00:00Z")


@pytest.mark.parametrize(
    "message",
    [
        f"What I did.\nTriage: {LIST}",
        f"What I did.\n\n**Triage:** {LIST}\n",
        f"What I did.\n```json\nTriage: {LIST}\n```",
        f"What I did.\nTriage:\n```json\n{LIST}\n```\nDone.",
    ],
)
def test_the_list_comes_out_of_the_message(message):
    assert triage.read_list(message, 1) == ("What I did.", {1: ("fixed", "It lost work.")})


@pytest.mark.parametrize(
    "said",
    ["What I did.", "Triage: later", "Triage: [{", 'Triage: ["fixed"]']
    + [
        f"Triage: {json.dumps([item])}"
        for item in (
            {"error": 2, "verdict": "fixed", "reason": "No such error."},
            {"error": True, "verdict": "fixed", "reason": "Not a number."},
            {"error": 1, "verdict": "merge", "reason": "No such verdict."},
            {"error": 1, "verdict": ["fixed"], "reason": "No text."},
            {"error": 1, "verdict": "fixed", "reason": ""},
        )
    ],
)
def test_what_does_not_fit_decides_nothing(said):
    assert triage.read_list(said, 1)[1] == {}


def test_a_reason_is_only_a_pointer():
    said = f"Triage: {LIST.replace('It lost', 'It lost ' + 'more ' * 50)}"
    ((_, why),) = triage.read_list(said, 1)[1].values()
    assert why.startswith("It lost more") and why.endswith(" …") and len(why) <= triage.MAX_REASON


def test_the_issue_keeps_what_was_decided(hub):
    record = triage.Record("owner/repo")
    record.give("Task", [error("`a`"), error("`b`")])
    record = triage.Record("owner/repo")
    known = record.of_task("Task")
    assert {n: e["name"] for n, e in known.items()} == {1: "`a`", 2: "`b`"}
    assert triage.Record("owner/repo").of_task("Another task") == {}
    why = "@somebody said --> <b> | `x`"
    record.decide("`a`", "fixed", why, pull=7, session="https://session")
    record.save()
    body = hub.issue["body"]
    assert (
        "| `'a'` | Fix in #7 | `@somebody said --> <b> / 'x'` | 2026-12-22 09:00 "
        f"| [error]({known[1]['trace']}), [session](https://session) |\n" in body
    )
    assert "| `'b'` | Not decided yet |  |" in body
    record.decide("`b`", "fixed", "Because.", pull=None)
    assert "| `'b'` | Fix in another change |" in record.row("`b`", record.entries["`b`"])
    record.decide("`a`", "owner", "It still happens after a second fix.")
    assert "| `'a'` | You have to look |" in record.row("`a`", record.entries["`a`"])
    assert body.split("<!-- state:")[1].count("-->") == 1
    assert triage.Record("owner/repo").entries["`a`"]["why"] == why


def test_one_line_says_what_a_session_decided():
    wait, fixed = {"verdict": "wait"}, {"verdict": "fixed", "pull": 7}
    assert triage.decided([wait]) == "Wait and see"
    assert triage.decided([fixed, wait, fixed, {}]) == (
        "2 × Fix in #7, 1 × Wait and see, 1 × Not decided yet"
    )


@pytest.mark.parametrize(("verdict", "given"), [(None, 2), ("next", 2), ("wait", 1), ("fixed", 1)])
def test_a_new_session_counts_until_the_error_is_settled(hub, verdict, given):
    record = triage.Record("owner/repo")
    record.give("Task", [error("`a`")])
    if verdict:
        record.decide("`a`", verdict, "Because.", fixes=1)
    record.give("Task 2", [error("`a`")])
    (entry,) = record.of_task("Task 2").values()
    assert (entry["given"], entry["fixes"]) == (given, int(bool(verdict)))
    assert "verdict" not in entry and record.of_task("Task") == {}


def test_the_issue_explains_every_decision():
    assert all(f"**{name}" in triage.INTRO for name in (*triage.VERDICTS.values(), "Fix in #"))
    assert f"**{triage.decision({})}**" in triage.INTRO


def test_old_decisions_go_and_the_text_stays_short_enough(hub):
    record = triage.Record("owner/repo")
    names = [f"`{n}` {'x' * 200}" for n in range(60)]
    record.give("Task", [error(name) for name in names])
    for name in record.entries:
        record.decide(name, "ignore", "y" * triage.MAX_REASON, session="s" * 130, sha="0" * 40)
    record.save()
    assert len(record.entries) == triage.KEEP and len(hub.issue["body"]) < 65_536
    first = next(iter(record.entries))
    record.entries[first]["at"] = "2026-01-01T00:00:00+00:00"
    record.save()
    assert first not in triage.Record("owner/repo").entries


def test_an_edited_issue_only_loses_its_memory(hub):
    hub.issue = {"number": 3, "html_url": "u", "title": triage.ISSUE, "body": "<!-- state: {x -->"}
    assert triage.Record("owner/repo").entries == {}
