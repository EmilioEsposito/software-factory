#!/usr/bin/env python3
"""Give the errors from production to one of the factory's agents, which decides what comes first.

The text of an error can hold somebody's private data, or words that a stranger wrote to steer an
AI. The agents can push to the repository, which can be public. So this program asks Logfire only for
facts, such as the type of an error and the line of code where it happened.
docs/logfire_investigate.md says more.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, needs_help, triage
from shared.settings import SETTINGS, FactoryError

LOGFIRE = "https://logfire-us.pydantic.dev"
TRACE = f"{LOGFIRE}/{SETTINGS.errors.project}?q=trace_id%3D%27{{}}%27"
DAYS = 7  # how far back it looks
MAX_ERRORS = 20  # how many errors one session gets
TOGETHER = 3  # how many causes one pull request may fix
MAX_GIVEN = 3  # how many sessions can leave an error undone before the owner gets it
FOLDERS = SETTINGS.errors.folders
OURS = "|".join(FOLDERS)
SERVICES = ", ".join(f"'{name}'" for name in SETTINGS.errors.services)

# One row for each kind of error, with what surrounds it: a tool, a route or a scheduled job.
# `refused` is the argument that a tool did not accept and the kind of problem, without the value.
# `place` is the last line of our own code in the stack trace, else the last one that the program put
# into `code_locations` itself, else the line that logged the error, else a line of a library. The text
# of an error can hold a line that looks like one of these. So `is_ours` checks our own lines, and the
# pattern for a library stops where the text begins, at the first line without an indent. Trace IDs start with the time, so the highest one is the newest, and
# `commit` is what production ran then: it stands behind the 32 characters of that ID.
# The error that began first comes first. That is only the order to read them in: the agent decides
# which matters most. `lately` helps it to see if an error goes on.
SQL = rf"""
WITH facts AS (
  SELECT
    trace_id, span_id, parent_span_id, start_timestamp, end_timestamp, duration, level, service_version,
    service_name, deployment_environment, http_route,
    coalesce(exception_type, attributes->>'exception_type') AS exception_type,
    http_response_status_code AS status,
    is_exception AND (attributes->>'logfire.exception.fingerprint') IS NOT NULL AS issue,
    split_part(
      split_part(coalesce(attributes->>'url.full', attributes->>'http.url'), '//', 2), '/', 1
    ) AS host,
    attributes->>'gen_ai.tool.name' AS tool,
    coalesce(attributes->>'job_name', attributes->>'scheduler_job_id') AS job,
    attributes->>'event' AS event,
    regexp_match(
      exception_message, '^\d+ validation errors? for \S+\s+(\w+)\s[^\[]*\[type=(\w+),'
    ) AS refused,
    coalesce(
      regexp_match(
        exception_stacktrace,
        '(?s).*\n[ |]+File "/[\w-]+/((?:{OURS})/[\w/-]+\.py)", line (\d+), in (\w+)'
      ),
      regexp_match(attributes->>'code_locations', '"(\w+\.py):(\d+):(\w+)"\s*\]$'),
      regexp_match(
        concat_ws(
          ' ',
          attributes->>'code.filepath', attributes->>'code.lineno', attributes->>'code.function'
        ),
        '^(?:/[\w-]+/)?([\w/-]+\.py) (\d+) (?:\S*\.)?(\w+)$'
      ),
      regexp_match(
        exception_stacktrace,
        '^Traceback [^\n]*\n(?:  [^\n]*\n)*  File "/(?:[\w-]+/)+(\.venv/[^"]+)", line (\d+), in (\w+)'
      )
    ) AS place
  FROM records
),
fine AS (
  SELECT trace_id, tool, max(start_timestamp) AS began
  FROM facts WHERE tool IS NOT NULL AND level < 17 AND NOT coalesce(issue, false)
  GROUP BY 1, 2
),
deploys AS (
  SELECT service_name, service_version, min(start_timestamp) AS began
  FROM facts WHERE deployment_environment = 'production' AND service_version IS NOT NULL
  GROUP BY 1, 2
)
SELECT
  e.service_name AS service,
  e.exception_type AS exception,
  e.status,
  CASE WHEN e.http_route IS NULL THEN e.host END AS host,
  coalesce(e.tool, p.tool) AS tool,
  e.refused[1] AS argument,
  e.refused[2] AS problem,
  coalesce(e.http_route, p.http_route) AS route,
  coalesce(e.job, p.job) AS job,
  e.event,
  concat(e.place[1], ':', e.place[2], ' in ', e.place[3]) AS place,
  count(*) AS times,
  round(max(e.duration)::numeric, 1) AS seconds,
  count(*) FILTER (WHERE e.end_timestamp > now() - INTERVAL '1 day') AS lately,
  nullif(count(*) FILTER (WHERE fine.began > e.end_timestamp), 0) AS recovered,
  nullif(count(*) FILTER (WHERE deploys.began IS NOT NULL), 0) AS deploying,
  min(e.end_timestamp) AS first,
  max(e.end_timestamp) AS last,
  max(e.trace_id) AS trace,
  substr(max(concat(e.trace_id, e.service_version)), 33) AS commit
FROM facts e LEFT JOIN facts p ON p.trace_id = e.trace_id AND p.span_id = e.parent_span_id
LEFT JOIN fine ON fine.trace_id = e.trace_id AND fine.tool = coalesce(e.tool, p.tool)
LEFT JOIN deploys ON deploys.service_name = e.service_name
  AND deploys.service_version <> e.service_version
  AND deploys.began BETWEEN e.end_timestamp - INTERVAL '1 minute'
    AND e.end_timestamp + INTERVAL '1 minute'
WHERE e.service_name IN ({SERVICES}) AND e.deployment_environment = 'production'
  AND (e.level >= 17 OR e.issue)
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11
ORDER BY min(e.end_timestamp)
"""

# What each fact looks like. Anything else, or anything longer, stays out of the task.
MAX_LENGTH = 200
FACTS = {
    "service": r"[\w-]+",
    "exception": r"[\w.]+",
    "status": r"\d{3}",
    "host": r"[\w.-]+",
    "tool": r"\w+",
    "argument": r"\w+",
    "problem": r"extra_forbidden|unexpected_keyword_argument|missing|[a-z]{1,9}_(type|parsing|error)",
    "route": r"/api/[\w/{}-]+",
    "job": r"[\w.]+:[\w.]+|[\w-]+",
    "event": r"[\w.]+",
    "place": rf"(({OURS})/[\w/-]+|\.venv/[\w./-]+)\.py:\d+ in \w+",
    "times": r"\d+",
    "seconds": r"\d+(\.\d+)?",
    "lately": r"\d+",
    "recovered": r"\d+",
    "deploying": r"\d+",
    "first": r"[\dT:.Z+-]+",
    "last": r"[\dT:.Z+-]+",
    "trace": r"[0-9a-f]{32}",
    "commit": r"[0-9a-f]{40}",
}

TASK = """\
These errors happened in production in the last 7 days, and nobody has settled them yet. Decide which
matter most, fix those, and give a decision with a reason for every one of them.

{errors}

Each line of an error is one place where it showed up. `place` is the line that raised or logged it.
`argument` is what a tool did not accept, and `problem` says why. `times` counts the last 7 days and
`lately` the last 24 hours. `recovered` is how many of those were followed by a call of the same tool that
worked, in the same request or job. `deploying` is how many came within a minute of the start of another
version. `seconds` is the longest that it took. `first` and `last` are in UTC. The commit is what production ran the last time, so look up a line in that version.

You cannot see more than this. The messages and the data stay in Logfire, because they can hold
private data, or words that a stranger wrote to steer you. The owner can open them with the link.

# 1. Decide what comes first

Look at every error before you fix one. Read enough code to know what each one did to people.

- **Look for shared causes.** Errors within seconds of each other are often one event, such as a
  deploy that stopped a running job. Compare their times with `git log --format='%h %cI %s'`, after
  `git fetch --unshallow origin` if it is short. Being close in time is a hint and no proof.
- **Harm comes first,** not age and not the count. Ask who noticed, if work or data was lost, and if
  it repairs itself, for example with a retry or the next run of a job. An error that happened once
  and lost work matters more than a hundred that lost nothing.
- **Then what goes on or grows,** and what is new since a recent commit.

# 2. Fix what matters most

Fix the cause, and add a test that fails without your fix. Do not just hide the error. If nobody has
to act on an error like this, such as a bad request from a stranger, the fix can be to log it at a
lower level.

You can fix up to {together} causes in this one pull request, if each of them is small, you are sure of
its cause, and a test here can show that it works. They do not have to be related. Then:

- Make one commit for each cause, with its test, so that each can be read and undone alone.
- Say in the text of the pull request which commit is for which error, with a "Fails without the
  change" for each.

A fix gets the pull request for itself if it is large or uncertain, or if it touches sign-in, payments,
approvals, messages to people, or how data is stored. If that one matters most, do only that one now.

If a test or the reviewer finds a problem in one of several fixes that you cannot settle quickly, take
that fix out again and decide `next` for its error. It must not hold up the others.

Give the pull request a title that names what it fixes, not the title of this task. If nothing needs
a change, push nothing.

# 3. Give your decisions

End your last message with one list, on a line that starts with `{mark}`. Do this each time that you
stop, also after a fix for a reviewer, and also when your instructions say that the last message is
only the text for a pull request. A program takes the list out. Every error needs an entry:

{mark} [{{"error": 1, "verdict": "fixed", "reason": "..."}}, {{"error": 2, "verdict": "wait", "reason": "..."}}]

| Verdict | When | What happens then |
| --- | --- | --- |
| `fixed` | Your pull request fixes it, or a later commit or an open pull request already does. | It comes back only if it happens again with that code live. |
| `next` | It needs a fix, but not in this pull request. | The next session gets it, with your reason. |
| `wait` | It may need a fix, but it did little harm and the facts are too thin. | It comes back when it happens again. |
| `ignore` | Nobody has to act, because the code already deals with it or it did no harm. | It comes back if it gets much more frequent. |
| `owner` | It did harm or could, and the facts fit several causes. Do not guess. | The owner opens the trace. Say what to look for. |

**Everybody can read the list,** because the repository can be public. So a reason has at most 12 plain
words and {length} characters: a pointer, such as `A retry worked seconds later.` or `A deploy cut off the
job.` Leave out names of people and customers, anything about security, and what the error did to them.

**Only the owner can read the rest of your message,** if you open no pull request. So write there, before the
list, what each error did to people and how you came to the verdict. The issue links to it. The text of
a pull request is as public as the list.

Do not use `owner` for an error that did no harm.
"""

# The summary of a run ends with the task, which has headings of its own.
SHOWN = """\
<details><summary>The task for the agent, with {count}</summary>

Everything below the line is the text that the agent gets, word for word. It also gets the same standing
instructions each time, which are not shown here:
[the factory's](https://github.com/EmilioEsposito/software-factory/tree/main/src/light_factory/agents/worker) and
[this repository's](https://github.com/{repo}/blob/main/.github/software-factory/worker.md).

---

{task}

</details>"""

CAME_BACK = (
    "**It came back.** {answer}. Production has had that code since, and it happened again. Find out "
    "why that was not enough before you change anything."
)


@dataclass
class Error:
    """All errors in one trace, because one error often causes the next."""

    name: str
    lines: list[str]
    trace: str
    commit: str | None
    times: int
    last: str
    is_placed: bool = False  # whether the name has a tool, a route or a job
    note: str = ""  # what an earlier session said about it

    @property
    def link(self) -> str:
        return TRACE.format(self.trace)

    def text(self, number: int) -> str:
        ran = f"Production ran commit `{self.commit}`. " if self.commit else ""
        link = f"{ran}For the owner: {self.link}"
        parts = [f"## {number}. {self.name}", "\n".join(self.lines), link, self.note]
        return "\n\n".join(part for part in parts if part)


def ask_logfire() -> list[dict]:
    since = datetime.now(UTC) - timedelta(days=DAYS)
    query = {"sql": SQL, "min_timestamp": since.isoformat(), "json_rows": "true"}
    token = {"Authorization": f"Bearer {os.environ['LOGFIRE_GHA_TOKEN']}"}
    url = f"{LOGFIRE}/v1/query?{urllib.parse.urlencode(query)}"
    request = urllib.request.Request(url, headers=token)

    def rows():
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return json.load(answer)["rows"]
        except (OSError, ValueError, KeyError) as error:
            # The answer itself stays out of the log, which is public.
            what = getattr(error, "code", type(error).__name__)
            raise FactoryError(f"Logfire did not answer: {what}") from None

    return github.wait_for(rows, minutes=3)


def in_our_code(words: str, files: str = "*.py") -> bool:
    """Tests do not count, because they hold made-up names."""
    search = ["git", "grep", "-qwF", "-e", words, "--", files, ":!*/tests/*"]
    return subprocess.run(search).returncode == 0


def function_of(place: str) -> str:
    return place.rsplit(" in ", 1)[-1]


def located(place: str) -> str:
    """The place with the whole path of its file. A program can log only the end of it."""
    file, colon, line = place.partition(":")
    if not re.fullmatch(r"[\w/-]+\.py", file) or re.match(rf"({OURS})/", file):
        return place
    search = ["git", "ls-files", "--", *(f":(glob){folder}/**/{file}" for folder in FOLDERS)]
    listed = subprocess.run(search, capture_output=True, text=True).stdout.splitlines()
    files = [path for path in listed if in_our_code(f"def {function_of(line)}", path)]
    return f"{files[0]}{colon}{line}" if len(files) == 1 else place


def is_ours(fact: str, value: str) -> bool:
    """Names that can come from outside have to be in our code, else a sentence could hide in one.

    An AI model can invent a tool or an argument, for example because a message told it to. A
    browser picks the host that takes its notifications. A line of code can come from the text of
    an error, so its file has to define its function.
    """
    if fact == "place" and not value.startswith(".venv/"):
        return in_our_code(f"def {function_of(value)}", value.split(":")[0])
    named = fact in ("tool", "argument", "host", "event") or (fact == "job" and ":" not in value)
    return not named or in_our_code(value)


def facts(row: dict) -> dict[str, str]:
    """What is safe to pass on from a row."""
    found = {name: str(row[name] or "") for name in FACTS}
    if len(found["place"]) <= MAX_LENGTH:
        found["place"] = located(found["place"])
    if len(SETTINGS.errors.services) == 1:
        del found["service"]  # it says nothing
    short = {name: value for name, value in found.items() if len(value) <= MAX_LENGTH}
    return {n: v for n, v in short.items() if re.fullmatch(FACTS[n], v) and is_ours(n, v)}


def title(error: dict[str, str]) -> str:
    what = "an error"
    if "exception" in error:
        what = f"`{error['exception'].rsplit('.', 1)[-1]}`"
    elif "status" in error:
        what = f"status {error['status']}"
        what += f" from `{error['host']}`" if "host" in error else ""
    where = [error[name] for name in ("tool", "route", "job", "event") if name in error][:1]
    if "place" in error:
        where.append(function_of(error["place"]))
    if "service" in error:
        what = f"{error['service']}: {what}"
    return f"{what[0].upper()}{what[1:]} in " + ", ".join(
        f"`{name}`" for name in dict.fromkeys(where)
    )


def is_same_moment(one: str, other: str) -> bool:
    if not one or not other:
        return False
    return abs(datetime.fromisoformat(one) - datetime.fromisoformat(other)) < timedelta(seconds=1)


def make_errors(rows: list[dict]) -> tuple[list[Error], int]:
    """The errors by trace, and how often one happened that says nothing about where to look."""
    found, seen, moments, nowhere = {}, set(), {}, 0
    for row in rows:
        fact = facts(row)
        trace, commit = fact.pop("trace", None), fact.pop("commit", None)
        around = {"tool", "route", "job", "event"} & set(fact)
        if not trace or not (around or "place" in fact):
            nowhere += int(fact.get("times", 1))
            continue
        same = fact.get("exception"), fact.get("place")
        times, last = int(fact.get("times", 1)), fact.get("last", "")
        if "exception" in fact and not around and same in seen:
            continue  # The scheduler and the web server log an exception again, on their own.
        seen.add(same)
        line = "- " + ", ".join(f"{name} `{value}`" for name, value in fact.items())
        # The scheduler also logs it in the trace of another job, and with the name of that one.
        copied = "exception" in fact and "job" in fact
        moment, other = moments.setdefault(same, (last, trace)) if copied else ("", trace)
        if error := found.get(trace) or (is_same_moment(moment, last) and found.get(other)):
            error.lines.append(line)
            if around and not error.is_placed:
                error.name, error.is_placed = title(fact), True  # it says more
            error.times, error.last = max(error.times, times), max(error.last, last)
        else:
            found[trace] = Error(title(fact), [line], trace, commit, times, last, bool(around))
    by_name = {}
    for error in found.values():
        if not (known := by_name.get(error.name)):
            by_name[error.name] = error
            continue
        newest = max(known, error, key=lambda one: one.last)
        known.trace, known.commit, known.last = newest.trace, newest.commit, newest.last
        known.lines += error.lines
        known.times += error.times
    return [*by_name.values()], nowhere


class Earlier:
    """If an earlier fix was live when an error happened again.

    Nobody has to watch a deploy for this. An error can take days to happen again, and then the
    commit that it ran on says if the fix was live.
    """

    def __init__(self, repo: str):
        self.repo = repo

    def read(self, path: str):
        """Read from GitHub's API, and survive a moment without it."""
        command = ("gh", "api", f"repos/{self.repo}/{path}")
        return github.wait_for(lambda: json.loads(github.run(*command)), minutes=2)

    def answer(self, entry: dict) -> tuple[str, list[str]] | None:
        """What was done about an error, and the commits that production needs before it can help.

        None if there is nothing to wait for, because the fix is not merged.
        """
        if number := entry.get("pull"):
            pull = self.read(f"pulls/{number}")
            if not pull["merged_at"]:
                return None
            commit = pull["merge_commit_sha"]
            return f"#{number} (`{commit}`) was meant to fix it", [commit]
        # The agent said that something else fixes it. That can be a pull request that was open then,
        # so all of those have to be live as well.
        open_then = [
            pull
            for pull in self.pulls()
            if pull["created_at"] <= entry["at"]
            and (pull["closed_at"] or entry["at"]) >= entry["start"]
        ]
        if any(pull["state"] == "open" for pull in open_then):
            return None
        merged = [pull["merge_commit_sha"] for pull in open_then if pull["merged_at"]]
        said = f"A session said on {entry['at'][:10]}, at commit `{entry['sha']}`: {entry['why']}"
        return said.rstrip("."), [entry["sha"], *merged]

    def pulls(self) -> list[dict]:
        path = "pulls?state=all&sort=created&direction=desc&per_page=100&page="
        found = [pull for page in (1, 2, 3) for pull in self.read(f"{path}{page}")]
        # A stranger can give a branch in a fork any name, but not the owner of that fork.
        ours = f"{self.repo.split('/')[0]}:factory-agent/"
        return [pull for pull in found if pull["head"]["label"].startswith(ours)]

    def has(self, commit: str, older: str) -> bool:
        compared = self.read(f"compare/{older}...{commit}?per_page=1")
        return compared["status"] in ("ahead", "identical")

    def came_back(self, entry: dict, error: Error) -> str | None:
        """What was done about it, if production already had that when the error happened."""
        if not error.commit or error.last <= entry["last"] or not (done := self.answer(entry)):
            return None
        said, commits = done
        return said if all(self.has(error.commit, older) for older in commits) else None


def look_back(
    record: triage.Record, errors: list[Error]
) -> tuple[list[Error], list[tuple[Error, str]], list[str]]:
    """The errors that a session should get now, what to ask the owner, and what is settled."""
    earlier, due, ask, settled = Earlier(record.repo), [], [], []
    for error in errors:
        entry = record.entries.get(error.name)
        if not entry:
            due.append(error)
            continue
        verdict, why, day = entry.get("verdict"), entry.get("why"), entry["at"][:10]
        note = None
        if triage.is_open(entry):
            if entry["given"] < MAX_GIVEN:
                note = f"A session on {day} left it for later: {why}"
                if not verdict:
                    note = f"A session on {day} got it too, and stopped before it decided."
            else:
                ask.append((error, f"{MAX_GIVEN} sessions had it and did not finish it"))
                record.decide(error.name, "owner", f"{MAX_GIVEN} sessions did not finish it.")
        elif verdict == "wait" and error.last > entry["last"]:
            note = f"A session on {day} chose to wait. It has happened again since. It said: {why}"
        elif verdict == "ignore" and error.times >= max(5, 3 * entry["times"]):
            note = (
                f"A session on {day} said that nobody has to act, when it had happened "
                f"{entry['times']} times in a week. It said: {why}"
            )
        elif verdict == "fixed" and (said := earlier.came_back(entry, error)):
            if entry.get("fixes", 0) < 2:
                note = CAME_BACK.format(answer=said)
            else:
                ask.append((error, "it still happens after a second fix"))
                record.decide(error.name, "owner", "It still happens after a second fix.")
        if note:
            error.note = note
            due.append(error)
        else:
            decided = triage.decision(record.entries[error.name])
            settled.append(f"- {error.name}: **{decided}**, on {day}. {why or ''}".rstrip())
    return due, ask, settled


def make_task(errors: list[Error]) -> str:
    return task_about("\n\n".join(error.text(n) for n, error in enumerate(errors, 1)))


def task_about(listed: str) -> str:
    return TASK.format(errors=listed, mark=triage.MARK, together=TOGETHER, length=triage.MAX_REASON)


def why_not(repo: str, errors: list[Error], due: list[Error]) -> str | None:
    """Why no session starts, if so."""
    if not errors:
        return f"there is no error to look into from the last {DAYS} days"
    if not due:
        return "every error is settled for now"
    if os.environ["AGENT_IS_ON"] != "true":
        return "the agents are switched off (`FACTORY_AGENTS`)"
    return github.no_room(repo)


def main() -> None:
    repo, is_dry_run = os.environ["GITHUB_REPOSITORY"], os.environ["DRY_RUN"] == "true"
    errors, nowhere = make_errors(ask_logfire())
    record = triage.Record(repo)
    due, ask, settled = look_back(record, errors)
    given = due[:MAX_ERRORS]
    reason = why_not(repo, errors, due)
    count = f"{len(given)} error{'s' if len(given) > 1 else ''}"
    # The answer comes first, because the rest can be long.
    if reason:
        start = "Dry run: would not start" if is_dry_run else "Did not start"
        github.report(f"# {start} the agent, because {reason}")
        answer = f"{'Dry run: no agent' if is_dry_run else 'No agent started'}: {reason}"
    else:
        start = "Dry run: would start" if is_dry_run else "Starting"
        github.report(f"# {start} the agent with {count}")
        answer = f"{'Dry run: would start the' if is_dry_run else 'Started the'} agent on {count}"
    github.output(answer=answer.replace("`", ""))  # the name of the next job, which is plain text
    if len(due) > len(given):
        github.report(f"{len(due) - len(given)} more have to wait for the next run.")
    if settled:
        github.report("## Settled for now, so not for the agent\n\n" + "\n".join(settled))
    if nowhere:
        github.report(
            f"Left out: {nowhere} errors without a route, a job, a tool or a line of code, because "
            "there is nowhere to look."
        )
    if given:
        github.summarize(SHOWN.format(count=count, repo=repo, task=make_task(given)))
        print("The summary of this run has the whole task.")
    if is_dry_run or os.environ["AGENT_IS_ON"] != "true":
        return
    if ask:
        for error, why in ask:
            needs_help.error_unclear(repo, error.name, why, error.link, error.text(1))
        record.save()
    if reason == github.FULL:
        needs_help.too_many_pulls(repo)
    elif not reason or not due:
        needs_help.settle(repo, needs_help.FULL)
    if not reason:
        title = f"{triage.TASK} ({datetime.now(UTC):%b %d, %H:%M} UTC)"
        record.give(title, given)
        github.output(task=title, run=github.start_agent(repo, title, make_task(given)))


if __name__ == "__main__":
    main()
