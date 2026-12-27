#!/usr/bin/env python3
"""Collect an AI's ratings of the factory's changes, and show if they come true.

    python ../software-factory/src/scorecard.py --json > facts.json
    python ../software-factory/src/risk.py prepare facts.json ratings.json cases
    ... for each folder in `cases`, an AI that knows nothing else writes its `answers.json` ...
    python ../software-factory/src/risk.py save ratings.json cases

`scorecard.py --ratings ratings.json` then compares them with what happened. Nothing here runs in the
workflows or decides about a merge. docs/risk.md says how the criteria learn from it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github
from shared.settings import FactoryError

CRITERIA = Path(__file__).parents[1] / "light_factory/agents/risk_rater/prompt.md"
FIELDS = {
    **{"type": str, "evidence": list, "failure": str, "noticed": str, "undo": str},
    **{"unproven": str, "decision": str, "harm": int, "chance": int},
}
MOST = 90_000  # characters of a diff that the AI gets to read
LOCKS = (":!*uv.lock", ":!*pnpm-lock.yaml")


def criteria() -> str:
    """A name for the criteria as they are now. Any edit makes a new one."""
    return hashlib.sha256(CRITERIA.read_bytes()).hexdigest()[:8]


def load(file: Path) -> dict:
    """The ratings by change, such as "12@<commit>", and then by the criteria they came from."""
    return json.loads(file.read_text()) if file.exists() else {}


def newest(ratings: dict, number: int, commit: str) -> dict | None:
    """The rating by the newest criteria that this change was rated with."""
    known = ratings.get(f"{number}@{commit}")
    return {"criteria": [*known][-1], **[*known.values()][-1]} if known else None


# --- What the AI gets to read ------------------------------------------------


def to_rate(facts: dict, ratings: dict) -> list[tuple[int, str]]:
    """Each version of a change that could have been merged, unless these criteria rated it.

    That is the newest one, and each one that the reviewer sent back, because those hold a known
    fault. The routine updates merge without an agent, so nobody has to judge them.
    """
    found = [
        (pull["number"], commit)
        for pull in facts["pulls"]
        if pull["kind"] != "routine update"
        for commit in dict.fromkeys(
            [*pull["sent_back"], *([pull["newest"]] if pull["outcome"] != "closed" else [])]
        )
    ]
    return [(n, c) for n, c in found if criteria() not in ratings.get(f"{n}@{c}", {})]


def write_case(repo: str, number: int, commit: str) -> str:
    """One change as the AI sees it: without its number, its reviews or what came later."""
    pull = json.loads(github.run("gh", "api", f"repos/{repo}/pulls/{number}"))
    github.run("git", "fetch", "origin", "main", commit)
    base = github.run("git", "merge-base", commit, "origin/main")
    if base == commit:  # A merge commit brought it to main, so ask from where it left.
        base = pull["base"]["sha"]
    diff = github.run("git", "diff", "-U8", base, commit, "--", ".", *LOCKS)
    if len(diff) > MOST:
        diff = f"{diff[:MOST]}\n[The rest of {len(diff)} characters is missing here.]"
    locks = github.run(
        *("git", "diff", "--stat", base, commit, "--"), *(lock[2:] for lock in LOCKS)
    )
    title, text = pull["title"], pull["body"] or ""
    if commit != pull["head"]["sha"]:  # A later task adds its title and a heading of its own.
        title, text = title.split("; ")[0], re.split(r"\n\n# ", text)[0]
    quoted = "\n".join(f"> {line}" for line in text.splitlines())
    return (
        f"# Title\n\n> {title}\n\n# What the author wrote\n\n{quoted}\n\n"
        f"# Changed lockfiles\n\n{locks or 'None.'}\n\n# Diff\n\n{diff}\n"
    )


def prepare(facts: dict, ratings: dict, folder: Path) -> list[str]:
    """Write a file for each change that has no rating yet, and return their names.

    Two versions of one pull request go into different folders, because the difference between them
    shows what the reviewer found.
    """
    folder.mkdir(parents=True)  # An old one could hold answers to something else.
    names, versions = {}, Counter()
    for number, commit in to_rate(facts, ratings):
        versions[number] += 1
        part = folder / str(versions[number])
        part.mkdir(exist_ok=True)
        (part / "criteria.md").write_text(CRITERIA.read_text())
        # So that neither the name nor the order tells anything.
        name = hashlib.sha256(f"{number}@{commit}".encode()).hexdigest()[:10]
        names[name] = f"{number}@{commit}"
        (part / f"{name}.md").write_text(write_case(facts["repo"], number, commit))
    folder.with_name(f"{folder.name}-key.json").write_text(
        json.dumps({"criteria": criteria(), "names": names}, indent=2)
    )
    return [*names]


def save(file: Path, folder: Path) -> int:
    """Add the AI's answers to the ratings. An answer that does not fit stops everything."""
    key = json.loads(folder.with_name(f"{folder.name}-key.json").read_text())
    answers, ratings = {}, load(file)
    for part in folder.glob("*/answers.json"):
        answers |= json.loads(part.read_text())
    if answers.keys() != key["names"].keys():
        odd = ", ".join(sorted(answers.keys() ^ key["names"].keys()))
        raise FactoryError(f"these are missing in the answers, or in the cases: {odd}")
    for name, answer in answers.items():
        check(name, answer)
        ratings.setdefault(key["names"][name], {})[key["criteria"]] = answer
    file.write_text(json.dumps(ratings, indent=2) + "\n")
    return len(answers)


def check(name: str, answer: dict) -> None:
    if answer.keys() != FIELDS.keys():
        raise FactoryError(f"{name} needs exactly these fields: {', '.join(FIELDS)}")
    for field, kind in FIELDS.items():
        if type(answer[field]) is not kind:
            raise FactoryError(f"{name}: {field} is no {kind.__name__}")
    if not (0 <= answer["chance"] <= 100 and 1 <= answer["harm"] <= 4):
        raise FactoryError(f"{name}: chance goes from 0 to 100, and harm from 1 to 4")


# --- If the ratings came true ------------------------------------------------


def outcome(pull: dict, commit: str) -> str | None:
    """What is known about this version of a change: its trouble, "fine", or nothing yet."""
    if commit in pull["sent_back"]:
        return "the reviewer found a fault"
    if pull["outcome"] != "merged" or commit != pull["newest"]:
        return None
    if pull["answer"] == "no":
        return "the owner's 👎"
    if any(item["repair"] for item in pull["changed_later"]):
        return "repaired later"
    if pull["failed_on_main"]:
        return "something failed on main"
    # A 👍 says that the change looked good. It does not show that it holds up.
    return "fine" if pull["watched"] else None


def pairs(rated: list[tuple[int, str]]) -> str:
    """How often a change with trouble got a higher chance than one without. Guessing gets half."""
    bad = [chance for chance, end in rated if end != "fine"]
    good = [chance for chance, end in rated if end == "fine"]
    right = sum((b > g) + (b == g) / 2 for b, g in product(bad, good))
    return f"{right:g} of {len(bad) * len(good)}" if bad and good else "-"


def table(head: list[str], rows: list[list]) -> str:
    lines = [head, ["---"] * len(head), *rows]
    cells = ([" ".join(str(cell).split()).replace("|", "\\|") for cell in line] for line in lines)
    return "\n".join(f"| {' | '.join(line)} |" for line in cells)


def report(facts: dict) -> str:
    """The ratings next to what happened, the riskiest first, and how good each criteria were."""
    pulls, rows, by_criteria = {p["number"]: p for p in facts["pulls"]}, [], {}
    waiting = 0
    for change, known in facts["ratings"].items():
        number, _, commit = change.partition("@")
        if not (pull := pulls.get(int(number))):
            continue
        end = outcome(pull, commit)
        for name, rating in known.items():
            by_criteria.setdefault(name, []).append((rating["chance"], end))
        # The owner should answer before seeing what the AI thinks, but does not have to answer.
        if commit == pull["newest"] and pull["asked"] and not pull["answer"] and not end:
            waiting += 1
            continue
        rating = newest(facts["ratings"], pull["number"], commit)
        version = "" if commit == pull["newest"] else f", version {commit[:8]}"
        rows.append(
            [
                *(rating["chance"], rating["harm"], f"[{number}]({pull['link']}){version}"),
                *(rating["type"], end or "too early to say", rating["failure"]),
                rating.get("decision") or "-",
            ]
        )
    if not by_criteria:
        return "Nothing is rated yet."
    rows.sort(key=lambda row: -row[0])
    compared = []
    for name, rated in by_criteria.items():
        ended = [(chance, end) for chance, end in rated if end]
        bad = sum(end != "fine" for _, end in ended)
        compared.append([name, len(rated), len(ended), bad, pairs(ended)])
    parts = [
        "What this means: docs/risk.md. Nothing merges because of it.",
        table(
            ["Criteria", "Rated", "Known end", "With trouble", "Trouble ranked above fine"],
            compared,
        ),
    ]
    if rows:
        head = ["Chance", "Harm", "Change", "Type", "What happened", "What the AI feared"]
        head.append("What only the owner can decide")
        parts.append(table(head, rows))
    if waiting:
        parts.append(
            f"{waiting} more are hidden until the owner answers the question under the change, or "
            "until its end is known, so that the rating cannot steer the answer."
        )
    return "\n\n".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect an AI's ratings of the changes here.")
    steps = parser.add_subparsers(dest="step", required=True)
    first, last = steps.add_parser("prepare"), steps.add_parser("save")
    first.add_argument("facts", type=Path)
    for step in (first, last):
        step.add_argument("ratings", type=Path)
        step.add_argument("folder", type=Path)
    wanted = parser.parse_args()
    try:
        if wanted.step == "save":
            print(f"Saved {save(wanted.ratings, wanted.folder)} ratings.")
        else:
            facts = json.loads(wanted.facts.read_text())
            names = prepare(facts, load(wanted.ratings), wanted.folder)
            print(f"{len(names)} changes to rate in {wanted.folder}.")
    except FactoryError as error:
        raise SystemExit(f"Stopped: {error}") from None


if __name__ == "__main__":
    main()
