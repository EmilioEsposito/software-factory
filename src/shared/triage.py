"""What the agents decided about each error from production, in one issue on GitHub.

The owner reads its table. The programs read the same facts from a comment in its text that the page
does not show: `errors.py` writes which errors it gives to a session, and
`agent_task.py` writes what the session decided. docs/logfire_investigate.md says what happens then.
"""

from __future__ import annotations

import json
import re
import textwrap
from collections import Counter
from datetime import UTC, datetime, timedelta

from shared import github

ISSUE = "Errors from production"
TASK = "Fix errors from production"  # how the title of each such task starts
AGAIN = "Look again at "  # and of a task about one error, after the owner looked at it
KEEP_DAYS = 30
KEEP = 40  # errors, because GitHub takes no text above 65,536 characters
MAX_REASON = 100  # characters, because the issue can be public and is only a pointer
MARK = "Triage:"  # what the agent's list starts with, in its last message

# What the agent can decide about an error, and what the table calls it.
VERDICTS = {
    "fixed": "Fix in another change",  # or in the agent's own pull request: see `decision`
    "next": "To fix next",
    "wait": "Wait and see",
    "ignore": "Nobody has to act",
    "owner": "You have to look",
}

INTRO = """\
What the factory's agents decided about each error in production, the newest first.

**Settled** means that the agents leave an error alone for now. It does not mean that a fix is merged or \
live. Each decision says when they look at the error again:

- **Fix in #…:** when it happens again although that pull request is merged and live. The pull request \
shows if it is merged. This table does not follow it.
- **Fix in another change:** when it happens again although that change is live.
- **Wait and see:** when it happens again.
- **Nobody has to act:** when it gets much more frequent.
- **You have to look:** only after you answer. An issue of its own, "Factory needs help: …", says how.

Not settled are **To fix next** and **Not decided yet**. The next session gets those.

A row goes away {days} days after its last decision. If the error still happens then, it counts as new.

[More about the decisions](https://github.com/EmilioEsposito/software-factory/blob/main/docs/logfire_investigate.md#what-it-decides). \
Only the owner can open the links in the last column. A program rewrites this text, so an edit gets lost.

| Error | Decision | Why | Last seen (UTC) | Details |
| --- | --- | --- | --- | --- |
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def read_list(message: str, count: int) -> tuple[str, dict[int, tuple[str, str]]]:
    """Split an agent's message into its words and its list: a verdict and a reason by number.

    An entry that does not fit is left out, and its error then counts as undecided.
    """
    words, mark, rest = message.rpartition(MARK)
    start = rest.find("[")
    if not mark or start < 0:
        return message, {}
    try:
        items, _ = json.JSONDecoder().raw_decode(rest[start:])
    except ValueError:
        return message, {}
    found = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        number, verdict, why = (item.get(name) for name in ("error", "verdict", "reason"))
        if type(number) is int and 1 <= number <= count and verdict in [*VERDICTS] and why:
            found[number] = verdict, textwrap.shorten(str(why), MAX_REASON, placeholder=" …")
    return re.sub(r"\s*(```\w*|[*`]+)?\s*$", "", words), found


def cell(text: str) -> str:
    """Plain text in a table. In code, a name with an @ notifies nobody and a link stays text."""
    return f"`{text.replace('`', "'").replace('|', '/')}`"


class Record:
    """The issue. Each error has its own entry, by its name."""

    def __init__(self, repo: str):
        self.repo = repo
        # Anybody can open an issue with this title, but not as the workflow.
        query = "creator=github-actions%5Bbot%5D&state=all&sort=created&direction=asc&per_page=100"
        path = f"repos/{repo}/issues?{query}"
        issues = github.wait_for(lambda: json.loads(github.run("gh", "api", path)), minutes=2)
        issue = next((one for one in issues or [] if one["title"] == ISSUE), None)
        self.number = issue and issue["number"]
        self.link = issue and issue["html_url"]
        found = re.search(r"<!-- state: (.*) -->", (issue or {}).get("body") or "")
        try:
            self.entries: dict[str, dict] = json.loads(found[1]) if found else {}
        except ValueError:  # Somebody edited it. The agents then look at the errors once more.
            self.entries = {}

    def of_task(self, title: str) -> dict[int, dict]:
        """The errors that this task got, by their number in it."""
        return {e["number"]: e | {"name": n} for n, e in self.entries.items() if e["task"] == title}

    def give_again(self, title: str) -> None:
        """Let a session decide once more about the error that its title names."""
        name = title.removeprefix(AGAIN)
        if name in self.entries:  # A row goes away after a while.
            known = {n: v for n, v in self.entries[name].items() if n not in ("verdict", "why")}
            self.entries[name] = known | {"task": title, "number": 1, "given": 1, "at": now()}
            self.save()

    def give(self, title: str, errors: list) -> None:
        """Write down which errors a session gets, before it starts."""
        for number, error in enumerate(errors, 1):
            before = self.entries.get(error.name, {})
            self.entries[error.name] = {
                "task": title,
                "number": number,
                # How often a session had it since the last decision that settled it
                "given": before.get("given", 0) + 1 if is_open(before) else 1,
                "fixes": before.get("fixes", 0),
                "times": error.times,
                "last": error.last,
                "trace": error.link,
                "at": now(),
            }
        self.save()

    def decide(self, name: str, verdict: str, why: str, **known) -> None:
        self.entries[name] |= {"verdict": verdict, "why": why, "at": now(), **known}

    def at_work(self, title: str, session: str) -> None:
        """Link the session while it is still at work."""
        for error in self.of_task(title).values():
            self.entries[error["name"]]["session"] = session
        self.save()

    def save(self) -> None:
        oldest = (datetime.now(UTC) - timedelta(days=KEEP_DAYS)).isoformat()
        newest = sorted(self.entries.items(), key=lambda item: item[1]["at"], reverse=True)
        self.entries = {name: entry for name, entry in newest[:KEEP] if entry["at"] > oldest}
        rows = [self.row(name, entry) for name, entry in self.entries.items()]
        # `>` is written as a code, so that no reason can end the comment.
        state = json.dumps(self.entries).replace(">", "\\u003e")
        body = f"{INTRO.format(days=KEEP_DAYS)}{'\n'.join(rows)}\n\n<!-- state: {state} -->"
        if self.number:
            path = f"repos/{self.repo}/issues/{self.number}"
            github.run("gh", "api", "-X", "PATCH", path, "-f", f"body={body}")
            return
        new = ("-f", f"title={ISSUE}", "-f", f"body={body}")
        made = json.loads(github.run("gh", "api", f"repos/{self.repo}/issues", *new))
        self.number, self.link = made["number"], made["html_url"]

    def row(self, name: str, entry: dict) -> str:
        links = f"[error]({entry['trace']})"
        if entry.get("session"):
            links += f", [session]({entry['session']})"
        why = cell(entry["why"]) if entry.get("why") else ""
        last = entry["last"][:16].replace("T", " ")
        return f"| {cell(name)} | {decision(entry)} | {why} | {last} | {links} |"


def decision(entry: dict) -> str:
    """What the table calls it. Nothing updates a row after a merge, so it says only where the fix is."""
    if entry.get("verdict") == "fixed" and entry.get("pull"):
        return f"Fix in #{entry['pull']}"
    return VERDICTS.get(entry.get("verdict"), "Not decided yet")


def decided(errors: list[dict]) -> str:
    """What a session decided about its errors, on one line and without their names."""
    counted = Counter(decision(error) for error in errors)
    if len(errors) == 1:
        return decision(errors[0])
    return ", ".join(f"{count} × {name}" for name, count in counted.items())


def told(errors: list[dict]) -> list[str]:
    """Each error with its decision, as in the table."""
    return [
        f"- {cell(error['name'])}: {decision(error)}. "
        + (cell(error["why"]) if error.get("why") else "")
        for error in errors
    ]


def is_open(entry: dict) -> bool:
    """Whether the sessions so far have not settled this error."""
    return entry.get("verdict") in (None, "next")
