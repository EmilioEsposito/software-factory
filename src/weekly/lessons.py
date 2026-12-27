#!/usr/bin/env python3
"""List what the owner said about the factory's pull requests and nobody has turned into a lesson yet.

    python ../software-factory/src/lessons.py

It runs in the folder of a repository that uses the factory, reads with `gh`, and changes nothing.
What it lists counts as new until its link stands in the repository's list of lessons.
The skill weekly-lessons says what a coding agent does with it each week.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github
from shared.settings import SETTINGS, FactoryError
from weekly import scorecard

LIST = Path(".github/software-factory/lessons.md")
KINDS = ("praise", "nit", "critique", "signal")
ROW = re.compile(r"\| *\[(\d{4}-\d\d-\d\d)\]\((\S+?)\) *\|")
FIRST_TIME = "no"


def read_list(text: str) -> list[dict]:
    """The rows of the table in the list. A row that does not fit stops everything, because its
    comment would come back as new every week."""
    lessons = []
    for number, line in enumerate(text.splitlines(), 1):
        if not re.match(r"\| *\[", line):
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
        found = ROW.match(line)
        if not found or len(cells) != 5 or cells[1] not in KINDS or not all(cells):
            raise FactoryError(f"{LIST}, line {number} is no row that lessons.py can read")
        _, kind, said, became, before = cells
        lessons.append(
            {
                "at": found[1],
                "link": found[2],
                "kind": kind,
                "said": said,
                "became": became,
                "again": before.lower() != FIRST_TIME,
            }
        )
    return lessons


def read_pull(repo: str, pull: dict) -> dict:
    number, link = pull["number"], pull["html_url"]
    path = f"repos/{repo}/pulls/{number}"
    comments = scorecard.pages(f"repos/{repo}/issues/{number}/comments")
    said = scorecard.owner_said(
        comments, scorecard.pages(f"{path}/comments"), scorecard.pages(f"{path}/reviews")
    )
    answer = scorecard.answer(repo, number, comments)
    # What the owner did instead of writing. The end of the link only tells these apart.
    signs = []
    if answer == "no":
        signs.append(("no", "gave it a 👎"))
    if pull["closed_at"] and not pull["merged_at"] and closed_by(repo, number) == SETTINGS.owner:
        signs.append(("closed", "closed it without merging"))
    if any(
        scorecard.login(commit) == SETTINGS.owner and len(commit["parents"]) == 1
        for commit in scorecard.pages(f"{path}/commits")
    ):
        signs.append(("edited", "pushed a commit of their own to it"))
    ended = pull["closed_at"] or pull["created_at"]
    said += [
        {"link": f"{link}#{end}", "at": ended, "where": None, "text": f"(no words: {what})"}
        for end, what in signs
    ]
    return {
        "number": number,
        "title": pull["title"],
        "at": pull["created_at"],
        "merged": bool(pull["merged_at"]),
        "answer": answer,
        "said": said,
    }


def closed_by(repo: str, number: int) -> str | None:
    whole = json.loads(github.run("gh", "api", f"repos/{repo}/issues/{number}"))
    return (whole["closed_by"] or {}).get("login")


def by_month(pulls: list[dict], lessons: list[dict]) -> str:
    answers, kinds, again = defaultdict(Counter), defaultdict(Counter), Counter()
    for pull in pulls:
        if pull["merged"]:
            answers[pull["at"][:7]][pull["answer"]] += 1
    for lesson in lessons:
        kinds[lesson["at"][:7]][lesson["kind"]] += 1
        again[lesson["at"][:7]] += lesson["again"]
    rows = [
        [
            month,
            *(answers[month][answer] for answer in ("yes", "no", None)),
            *(kinds[month][kind] for kind in KINDS),
            again[month],
        ]
        for month in sorted({*answers, *kinds})
    ]
    head = ["Month", "👍", "👎", "No answer", "Praise", "Nits", "Critiques", "Signals"]
    return scorecard.table([*head, "Had to say it again"], rows)


def report(repo: str, pulls: list[dict], lessons: list[dict]) -> str:
    known = {lesson["link"] for lesson in lessons}
    new = [
        f"- [{words['at'][:10]}]({words['link']}) on {pull['number']} ({pull['title']})"
        + (f", at {words['where']}" if words["where"] else "")
        + f": {words['text']}"
        for pull in sorted(pulls, key=lambda pull: pull["number"])
        for words in pull["said"]
        if words["link"] not in known
    ]
    waiting = [
        f"- [{lesson['at']}]({lesson['link']}): {lesson['said']}"
        for lesson in lessons
        if lesson["became"].lower().startswith("waits")
    ]
    return "\n\n".join(
        [
            f"# What the owner said about the factory's pull requests in {repo}",
            by_month(pulls, lessons),
            "## New, so not in the list yet",
            "\n".join(new) or "Nothing.",
            "## Waits for a second time",
            "\n".join(waiting) or "Nothing.",
        ]
    )


def main() -> None:
    try:
        repo = scorecard.this_repo()
        lessons = read_list(LIST.read_text(encoding="utf-8")) if LIST.exists() else []
        pulls = scorecard.at_once(lambda pull: read_pull(repo, pull), scorecard.factory_pulls(repo))
        print(report(repo, pulls, lessons))
    except FactoryError as error:
        raise SystemExit(f"No list: {error}")


if __name__ == "__main__":
    main()
