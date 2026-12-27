"""The list of what the owner said, and what became of it."""

import pytest

from shared.settings import SETTINGS, FactoryError
from weekly import lessons, scorecard

OWNER, WORKER = {"login": SETTINGS.owner}, {"login": "worker-bot[bot]"}
AT = "2026-01-05T08:00:00Z"
PULL = {
    **{"number": 9, "title": "A blue door", "html_url": "https://github.com/o/r/pull/9"},
    **{"created_at": AT, "closed_at": AT, "merged_at": None},
}
HEAD = (
    "| When | Kind | What the owner said | What it became | Said before |\n|---|---|---|---|---|\n"
)


def row(link="link", kind="nit", became="A test", before="no") -> str:
    return f"| [2026-01-05]({link}) | {kind} | Too blue \\| dark | {became} | {before} |\n"


@pytest.fixture
def hub(monkeypatch):
    """What GitHub says about the pull request. The test changes what matters to it."""
    said = {
        "issues/9/comments": [
            {"user": OWNER, "body": "Too blue.", "html_url": "comment", "created_at": AT}
        ],
        **{"pulls/9/comments": [], "pulls/9/reviews": [], "issues/9/reactions": []},
        "pulls/9/commits": [{"author": WORKER, "parents": [1]}],
    }
    monkeypatch.setattr(scorecard, "pages", lambda path: said[path.removeprefix("repos/o/r/")])
    monkeypatch.setattr(lessons, "closed_by", lambda repo, number: WORKER["login"])
    return said


def links(pull: dict) -> list[str]:
    return [words["link"] for words in lessons.read_pull("o/r", pull)["said"]]


def test_the_owners_words_are_new_until_their_link_is_in_the_list(hub):
    pulls = [lessons.read_pull("o/r", PULL)]
    new = "- [2026-01-05](comment) on 9 (A blue door): Too blue."
    assert new in lessons.report("o/r", pulls, [])
    known = lessons.read_list(HEAD + row(link="comment"))
    assert new not in lessons.report("o/r", pulls, known)


def test_one_comment_can_make_several_points(hub):
    kinds = ("praise", "nit", "critique")
    known = lessons.read_list(HEAD + "".join(row(link="comment", kind=kind) for kind in kinds))
    text = lessons.report("o/r", [lessons.read_pull("o/r", PULL)], known)
    assert "| 2026-01 | 0 | 0 | 0 | 1 | 1 | 1 | 0 | 0 |" in text and "Too blue." not in text


def test_what_the_owner_did_without_words_is_listed_too(hub, monkeypatch):
    assert links(PULL) == ["comment"]
    hub["issues/9/reactions"] = [{"user": OWNER, "content": "-1"}]
    hub["pulls/9/commits"] += [{"author": OWNER, "parents": [1]}]
    monkeypatch.setattr(lessons, "closed_by", lambda repo, number: SETTINGS.owner)
    ends = ["#no", "#closed", "#edited"]
    assert links(PULL) == ["comment", *(PULL["html_url"] + end for end in ends)]
    assert PULL["html_url"] + "#closed" not in links({**PULL, "merged_at": AT})


def test_a_thumb_up_and_a_newer_main_are_no_signals(hub):
    hub["issues/9/reactions"] = [{"user": OWNER, "content": "+1"}]
    hub["pulls/9/commits"] = [{"author": OWNER, "parents": [1, 2]}]
    assert links(PULL) == ["comment"]


def test_the_months_show_how_often_the_owner_had_to_repeat_it():
    merged = {"at": AT, "merged": True, "said": [], "number": 9, "title": "A"}
    pulls = [{**merged, "answer": "yes"}, {**merged, "answer": None}]
    known = lessons.read_list(
        HEAD + row() + row(kind="praise", became="Waits: vague") + row(before="2026-01-05")
    )
    text = lessons.report("o/r", pulls, known)
    assert "| 2026-01 | 1 | 0 | 1 | 1 | 2 | 0 | 0 | 1 |" in text
    assert text.count("Too blue \\| dark") == 1, "only what waits is shown again"


@pytest.mark.parametrize(
    "wrong",
    [row(kind="idea"), row(became=""), "| [January 5](link) | nit | a | b | no |", "| [a |"],
)
def test_a_row_that_does_not_fit_stops_it(wrong):
    with pytest.raises(FactoryError, match="line 3"):
        lessons.read_list(HEAD + wrong)


def test_the_example_in_the_guide_can_be_read():
    text = (lessons.Path(__file__).parents[1] / "docs/lessons.md").read_text()
    (example,) = lessons.read_list(text)
    assert example["kind"] == "critique" and not example["again"]
