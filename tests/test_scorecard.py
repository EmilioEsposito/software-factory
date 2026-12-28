"""Offline checks for the program that shows how well the factory does."""

import json
import re
from pathlib import Path

import pytest

from shared import github
from shared.settings import SETTINGS
from weekly import scorecard

WORKER, REVIEWER = {"login": "worker-bot[bot]"}, {"login": "reviewer-bot[bot]"}
OWNER = {"login": SETTINGS.owner}
ASKED = {"id": 5, "user": REVIEWER, "body": f"Ready.\n\n{scorecard.QUESTION} React."}
AT = "2026-01-05T08:00:00Z "
SESSION = "https://platform.claude.com/workspaces/w/agents/sessions/s"


@pytest.fixture
def answers(monkeypatch):
    """What GitHub's API says for each path. A path that is missing here stops the test."""
    known = {}

    def run(*command):
        assert command[:2] == ("gh", "api") and len(command) == 3, "it may only read"
        path = re.sub(r"[?&]per_page=100&page=1$", "", command[2])
        return json.dumps(known[path.removeprefix("repos/o/r/")])

    monkeypatch.setattr(github, "run", run)
    return known


def log(*lines: str) -> str:
    return "\n".join(AT + line for line in lines)


# --- The owner's answer ------------------------------------------------------


@pytest.mark.parametrize(
    ("reactions", "expected"),
    [
        ([], None),
        ([(OWNER, "+1")], "yes"),
        ([(OWNER, "-1")], "no"),
        ([(OWNER, "+1"), (OWNER, "-1")], "no"),  # trouble came later
        ([(OWNER, "heart")], None),
        ([({"login": "a-stranger"}, "+1"), (REVIEWER, "+1")], None),
    ],
)
def test_only_the_owners_thumb_is_an_answer(answers, reactions, expected):
    answers["issues/comments/5/reactions"] = [
        {"user": user, "content": content} for user, content in reactions
    ]
    answers["issues/9/reactions"] = []
    assert scorecard.answer("o/r", 9, [ASKED]) == expected


def test_a_thumb_on_the_pull_request_itself_counts_too(answers):
    answers["issues/comments/5/reactions"] = []
    answers["issues/9/reactions"] = [{"user": OWNER, "content": "-1"}]
    assert scorecard.answer("o/r", 9, [ASKED]) == "no"


def test_the_question_in_its_old_words_still_counts(answers):
    old = {**ASKED, "body": "**Could this have merged without you?** React."}
    answers["issues/comments/5/reactions"] = [{"user": OWNER, "content": "+1"}]
    assert scorecard.was_asked([old]) and scorecard.answer("o/r", 9, [old]) == "yes"


def test_a_strangers_copy_of_the_question_does_not_count(answers):
    answers["issues/9/reactions"] = []
    assert scorecard.answer("o/r", 9, [{**ASKED, "user": {"login": "a-stranger"}}]) is None


# --- One run -----------------------------------------------------------------


def test_a_run_tells_what_it_cost_and_how_often_it_went_back():
    found = scorecard.read_try(
        log(
            "The worker stopped: done. Cost: $9.00",  # the text of a task comes first
            f"The worker is at work: {SESSION}",
            "The worker stopped: done. Cost: $1.10",
            "Its pull request: https://github.com/o/r/pull/9",
            "The reviewer is at work with Claude Code in this job: Review: A blue door",
            "The reviewer stopped: done. It used the Claude plan. At the API, up to $0.58",
            "The reviewer asks for changes.",
            "The worker stopped: done. Cost: $1.25",
        )
    )
    # The second time, the worker's session says what all of it cost.
    expected = {"dollars": 1.25, "on_plan": 0.58, "fixes": 1, "pull": 9, "end": "done"}
    assert found == {**expected, "known": True, "why": None, "found_by": {"reviewer": 1}}


def test_each_new_review_counts_in_full():
    review = "The reviewer is at work on Codex, in session `s`"
    found = scorecard.read_try(
        log(
            f"The worker is at work: {SESSION}",
            "The worker stopped: done. Cost: $1.11",
            review,
            "The reviewer stopped: done. Cost: $0.47",
            "The worker stopped: done. Cost: $2.33",
            review,
            "The reviewer stopped: done. Cost: $0.41",
            "The worker stopped: retries_exhausted. Cost: $3.62",
        )
    )
    assert (found["dollars"], found["known"], found["fixes"]) == (4.5, True, 2)


def test_a_cost_that_openai_did_not_say_is_no_price():
    lines = [f"The worker is at work: {SESSION}", "The worker stopped: done. Cost: $0.78"]
    reviewer = "The reviewer is at work on Codex, in session `s`"
    guess = [*lines, reviewer, "The reviewer stopped: done. Cost: $7.22"]
    price = [*lines, reviewer, "The reviewer stopped: done. Cost: $0.36"]
    found = [scorecard.read_try(log(*some)) for some in (guess, price)]
    assert [(one["dollars"], one["known"]) for one in found] == [(0.78, False), (1.14, True)]


def test_a_worker_on_codex_counts_too():
    start = "The worker is at work on Codex, in session `s`"
    text = "The worker stopped: done. Cost: $9.00"  # the text of a task comes first
    price = scorecard.read_try(log(text, start, "The worker stopped: done. Cost: $1.10"))
    guess = scorecard.read_try(log(text, start, "The worker stopped: done. Cost: $8.00"))
    assert [(one["dollars"], one["known"]) for one in (price, guess)] == [(1.1, True), (0, False)]


@pytest.mark.parametrize(
    ("line", "end"),
    [
        ("**Stopped:** BadRequestError at codex.py:135: too large", "the factory broke"),
        ("**Stopped:** no pull request (done): I could not", "stopped early"),
        ("Nothing to do: it is fixed already", "nothing to do"),
    ],
)
def test_a_mistake_of_ours_is_not_the_agents(line, end):
    assert scorecard.read_try(log(f"The worker is at work: {SESSION}", line))["end"] == end


def test_a_run_without_a_log_does_not_look_free():
    assert scorecard.read_try("")["known"] is False


# --- One pull request --------------------------------------------------------


@pytest.mark.parametrize(
    ("branch", "files", "expected"),
    [
        ("dependency-factory/1", ["uv.lock"], "routine update"),
        ("factory-agent/1-1", ["uv.lock", "api/pyproject.toml"], "versions only"),
        ("factory-agent/1-1", ["docs/a.md", "api/tests/test_a.py"], "tests and docs"),
        ("factory-agent/1-1", ["uv.lock", "api/main.py"], "upgrade with code"),
        ("factory-agent/1-1", ["api/main.py", "api/tests/test_a.py"], "code"),
    ],
)
def test_the_files_decide_the_kind(branch, files, expected):
    assert scorecard.kind(branch, files) == expected


def test_the_proof_that_the_worker_is_told_to_write_is_found():
    text = (
        Path(scorecard.__file__).parents[1] / "light_factory/agents/worker/prompt.md"
    ).read_text()
    assert len(scorecard.proof(text[text.index("## Validation") :])) == 2
    assert scorecard.proof("It works.") == []


@pytest.mark.parametrize(
    ("before", "approved", "changes"), [("approved", True, 1), ("changes_requested", False, 2)]
)
def test_what_happened_before_the_merge(answers, before, approved, changes):
    pull = {
        **{"number": 9, "title": "A blue door; A red one", "body": "It is blue."},
        **{"html_url": "link", "user": WORKER, "head": {"ref": "factory-agent/1-1", "sha": "b"}},
        **{"created_at": "2026-01-05T08:00:00Z", "merged_at": "2026-01-05T12:00:00Z"},
        **{"closed_at": "2026-01-05T12:00:00Z", "merge_commit_sha": "abc"},
    }
    reviews = [("CHANGES_REQUESTED", REVIEWER), ("COMMENTED", WORKER), ("DISMISSED", REVIEWER)]
    answers |= {
        "pulls/9": {"merged_by": OWNER},
        "pulls/9/files": [{"filename": "door.py"}],
        "pulls/9/reviews": [
            {"id": place, "state": state, "user": who, "body": "", "commit_id": "ab"[place // 2]}
            for place, (state, who) in enumerate(reviews)
        ]
        + [
            {
                **{"id": 7, "state": "COMMENTED", "user": OWNER, "body": "Good, but slow."},
                **{"commit_id": "b", "html_url": "on-review", "submitted_at": AT},
            }
        ],
        "issues/9/timeline": [
            {"event": "labeled"},
            {"event": "review_dismissed", "dismissed_review": {"review_id": 2, "state": before}},
        ],
        "pulls/9/comments": [
            {
                **{"user": OWNER, "body": "Why\nblue?", "html_url": "on-line"},
                **{"path": "door.py", "line": None, "original_line": 3, "created_at": AT},
            },
            {"user": OWNER, "body": "Done.\n_Generated by [Claude Code](https://claude.ai/code)_"},
            {"user": {"login": "a-stranger"}, "body": "Red!"},
        ],
        "pulls/9/commits": [
            {"author": WORKER, "parents": [1]},
            {"author": OWNER, "parents": [1]},
            {"author": OWNER, "parents": [1, 2]},  # only brings the newest main
        ],
        "issues/9/comments": [
            {**ASKED, "created_at": "2026-01-05T10:00:00Z"},
            {"user": OWNER, "body": "Nice.", "html_url": "on-pull", "created_at": AT},
        ],
        "issues/comments/5/reactions": [{"user": OWNER, "content": "+1"}],
    }
    tries = [
        {"branch": "factory-agent/1-1", "pull": None, "dollars": 1.0, "on_plan": 0, "fixes": 1},
        {"branch": "factory-agent/2-1", "pull": 9, "dollars": 0.5, "on_plan": 0, "fixes": 0},
        {"branch": "factory-agent/3-1", "pull": 8, "dollars": 7.0, "on_plan": 0, "fixes": 0},
    ]
    found = scorecard.read_pull("o/r", pull, tries)
    expected = {
        **{"outcome": "merged", "kind": "code", "title": "A blue door", "by_factory": False},
        **{"tries": 2, "fixes": 1, "dollars": 1.5, "hours_waited": 2.0, "answer": "yes"},
        **{"asked_for_changes": changes, "approved": approved, "owner_edits": 1, "asked": True},
        **{
            "owner_said": [
                {"link": "on-pull", "at": AT, "where": None, "text": "Nice."},
                {"link": "on-line", "at": AT, "where": "door.py, line 3", "text": "Why blue?"},
                {"link": "on-review", "at": AT, "where": None, "text": "Good, but slow."},
            ]
        },
        **{"newest": "b", "sent_back": ["a", "b"][:changes]},
    }
    assert {name: found[name] for name in expected} == expected


# --- After the merge ---------------------------------------------------------


def test_a_later_commit_counts_only_if_it_changes_the_same_lines(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*command, day=1):
        when = f"2026-01-{day:02}T08:00:00Z"
        who = ("-c", "user.name=t", "-c", "user.email=t@t.invalid")
        dates = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        return github.run("git", *who, *command, env=dates)

    def commit(title: str, text: str, day: int, name="door.py") -> str:
        (tmp_path / name).write_text(text)
        git("add", "-A")
        git("commit", "-q", "-m", title, day=day)
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    first = commit("Start", "a\nb\nc\n", 1)
    ours = commit("Paint it", "a\nBLUE\nc\n", 2)
    commit("Another line", "a\nBLUE\nc\nd\n", 3)
    commit("Another old line", "A\nBLUE\nc\nd\n", 4)
    commit("Another file", "BLUE\n", 5, name="wall.py")
    commit("Fix the paint", "A\nblue\nc\nd\n", 6)
    commit("Too late", "A\n\nc\nd\n", 28)
    found = scorecard.changed_later(ours, "2026-01-02T08:00:00+00:00")
    assert [(one["title"], one["repair"]) for one in found] == [("Fix the paint", True)]
    # Without the commit before it, Git would credit this one with every line.
    assert scorecard.has_history(ours) and not scorecard.has_history(first)


def test_the_report_gives_counts_and_no_percentages():
    pull = {
        **{"number": 9, "title": "A | B", "link": "link", "kind": "code", "outcome": "merged"},
        **{"by_factory": False, "tries": 1, "fixes": 0, "approved": True, "owner_edits": 0},
        **{
            "owner_said": [{"link": "comment", "text": "Too blue."}],
            "hours_waited": 2.0,
            "dollars": 1.0,
            "on_plan": 0,
            "proof": [],
        },
        **{"failed_on_main": [], "changed_later": [], "watched": False, "clean": True},
        **{"answer": None, "asked": True, "asked_for_changes": 0},
    }
    facts = {"repo": "o/r", "at": "now", "pulls": [pull], "tries": []}
    text = scorecard.report(facts)
    assert "| Merged cleanly | 1 of 1 |" in text and "days ago | 1 of 1 |" in text
    assert "[9](comment): Too blue." in text and "A \\| B" in text and "%" not in text
    assert "👍, 👎 and no answer | 0, 0 and 1 |" in text and "| open |" in text
    never = scorecard.report({**facts, "pulls": [{**pull, "asked": False}]})
    assert "👍, 👎 and no answer | 0, 0 and 0 |" in never and "| not asked |" in never
    assert "0: none" in scorecard.report({**facts, "pulls": []})
