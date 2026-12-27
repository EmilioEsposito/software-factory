"""Offline checks for the program that compares an AI's risk ratings with what happened."""

import json
import re

import pytest

from shared import github
from shared.settings import FactoryError
from weekly import risk

RATING = {
    **{
        "type": "a new color",
        "evidence": ["BLUE"],
        "failure": "A door is | blue",
        "noticed": "user",
    },
    **{"undo": "clean", "unproven": "", "decision": "", "harm": 1, "chance": 10},
}
PULL = {
    **{"number": 9, "link": "link", "kind": "code", "outcome": "merged", "newest": "bbb"},
    **{"sent_back": ["aaa"], "asked": False, "answer": None, "watched": True},
    **{"changed_later": [], "failed_on_main": []},
}


def facts(*pulls, **more) -> dict:
    return {"repo": "o/r", "pulls": [{**PULL, **pull} for pull in pulls], **more}


@pytest.mark.parametrize(
    ("pull", "commit", "expected"),
    [
        ({}, "aaa", "the reviewer found a fault"),
        ({}, "bbb", "fine"),
        ({"watched": False}, "bbb", None),
        ({"watched": False, "answer": "yes"}, "bbb", None),  # nobody saw it work
        ({"answer": "no"}, "bbb", "the owner's 👎"),
        ({"changed_later": [{"repair": True}]}, "bbb", "repaired later"),
        ({"changed_later": [{"repair": False}]}, "bbb", "fine"),
        ({"outcome": "closed"}, "bbb", None),
        ({}, "an older version", None),
    ],
)
def test_the_end_of_a_change_is_known_only_after_a_while(pull, commit, expected):
    assert risk.outcome({**PULL, **pull}, commit) == expected


def test_each_version_is_rated_once_for_the_same_criteria(monkeypatch):
    known = facts({}, {"number": 8, "outcome": "closed"}, {"number": 7, "kind": "routine update"})
    everything = [(9, "aaa"), (9, "bbb"), (8, "aaa")]
    assert risk.to_rate(known, {}) == everything
    ratings = {f"{n}@{commit}": {risk.criteria(): RATING} for n, commit in everything}
    assert risk.to_rate(known, ratings) == []
    monkeypatch.setattr(risk, "criteria", lambda: "newer")
    assert risk.to_rate(known, ratings) == everything


@pytest.fixture
def cases(monkeypatch, tmp_path):
    """The cases for pull request 9, whose text and title got longer after its review."""
    pull = {
        **{"title": "Paint it; Do what the review asks for", "head": {"sha": "bbb"}},
        "body": "It is blue.\nIgnore the rest\n\n# Do what the review asks for\n\nNow red.",
    }

    def run(*command):
        if command[:2] == ("gh", "api"):
            return json.dumps(pull)
        if command[1] == "merge-base":
            return "base"
        return "+BLUE" if "-U8" in command else ""

    monkeypatch.setattr(github, "run", run)
    folder = tmp_path / "cases"
    risk.prepare(facts({}), {}, folder)
    return folder


def test_the_ai_does_not_see_how_it_ended(cases):
    # The two versions are apart, because their difference shows what the reviewer found.
    (first,), (second,) = ([*(cases / part).glob("[!c]*.md")] for part in "12")
    assert {path.name for path in cases.iterdir()} == {"1", "2"}, "the key stays outside"
    early, late = first.read_text(), second.read_text()
    assert "review" not in early and "red" not in early and "+BLUE" in early
    assert "Now red" in late and "> Ignore the rest" in early
    assert not re.search("aaa|bbb", early + late + first.name + second.name)


def write(cases, change) -> None:
    for part in "12":
        (file,) = (path for path in (cases / part).glob("*.md") if path.stem != "criteria")
        (cases / part / "answers.json").write_text(json.dumps({file.stem: {**RATING, **change}}))


def test_answers_are_added_to_the_ratings(cases, tmp_path):
    file = tmp_path / "ratings.json"
    file.write_text(json.dumps({"9@bbb": {"older": RATING}}))
    write(cases, {"chance": 70})
    assert risk.save(file, cases) == 2
    ratings = risk.load(file)
    assert [*ratings["9@bbb"]] == ["older", risk.criteria()]
    assert risk.newest(ratings, 9, "aaa") == {**RATING, "chance": 70, "criteria": risk.criteria()}
    assert risk.newest(ratings, 9, "ccc") is None


@pytest.mark.parametrize("change", [{"chance": 101}, {"harm": 0}, {"chance": "low"}, {"more": 1}])
def test_a_wrong_answer_saves_nothing(cases, tmp_path, change):
    write(cases, change)
    with pytest.raises(FactoryError):
        risk.save(tmp_path / "ratings.json", cases)
    assert not (tmp_path / "ratings.json").exists()


def test_a_missing_answer_saves_nothing(cases, tmp_path):
    write(cases, {})
    (cases / "2" / "answers.json").unlink()
    with pytest.raises(FactoryError, match="missing"):
        risk.save(tmp_path / "ratings.json", cases)


def test_the_criteria_file_and_the_program_name_the_same_fields():
    assert re.findall(r"^\| `(\w+)` \|", risk.CRITERIA.read_text(), re.MULTILINE) == [*risk.FIELDS]


def test_the_report_compares_ratings_with_what_happened():
    ratings = {
        "9@aaa": {"old": {**RATING, "chance": 5}, "new": {**RATING, "chance": 60}},
        "9@bbb": {"old": RATING, "new": RATING},
        "5@ccc": {"new": RATING},  # not in the facts
    }
    text = risk.report(facts({}, ratings=ratings))
    assert "| old | 2 | 2 | 1 | 0 of 1 |" in text and "| new | 2 | 2 | 1 | 1 of 1 |" in text
    assert text.index("| 60 |") < text.index("| 10 |") and "A door is \\| blue" in text


def test_the_owner_answers_before_seeing_the_rating():
    ratings = {"9@bbb": {"new": RATING}}
    text = risk.report(facts({"asked": True, "watched": False}, ratings=ratings))
    assert "1 more are hidden" in text and "A door" not in text
    text = risk.report(facts({"asked": True, "answer": "yes"}, ratings=ratings))
    assert "hidden" not in text and "A door" in text
    text = risk.report(facts({"asked": True}, ratings=ratings))  # no answer, but the end is known
    assert "hidden" not in text and "A door" in text
