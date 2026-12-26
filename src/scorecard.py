#!/usr/bin/env python3
"""Show how well the factory does, from what GitHub already has about its pull requests.

    python ../software-factory/src/scorecard.py            a report in Markdown
    python ../software-factory/src/scorecard.py --json     the same facts, for another program

It runs in the folder of a repository that uses the factory, reads with `gh`, and changes nothing.
docs/scorecard.md says what each number means, and what it cannot show.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import github
from settings import SETTINGS, FactoryError

DAYS = 14  # how long a merged change is watched for a later fix
REMIND = 3  # how many changes without an answer the next comment names
QUESTION = "**Could this have merged without you?**"  # finds the comment again, so keep the words
VERSIONS = re.compile(
    r"(^|/)(package\.json|pnpm-lock\.yaml|pnpm-workspace\.yaml|pyproject\.toml|uv\.lock)$"
)
LOCKS = re.compile(r"(^|/)(pnpm-lock\.yaml|uv\.lock)$")
SAFE = re.compile(r"\.md$|(^|/)(docs|tests?|e2e|__tests__)/|\.(test|spec)\.\w+$|(^|/)test_\w+\.py$")
# Lines that factory_agent.py and the platforms print. The older ones say it a little differently.
COST = re.compile(r"^(?:The \w+|It) stopped.*?\$(\d+\.\d\d)")
STOPPED = re.compile(r"\*\*Stopped:\*\* (.*)")
# `github.explain` names the place only for a mistake in our own code or a service that failed.
BROKE = re.compile(r"^\w+ at \w+\.py:\d+: ")
REPAIR = re.compile(r"\b(revert|fix|repair|restore|hotfix)", re.IGNORECASE)


def pages(path: str, key: str | None = None) -> list[dict]:
    """Everything in a list on GitHub. `gh api --paginate` can stop early without a word."""
    found, page = [], 1
    while True:
        joint = "&" if "?" in path else "?"
        answer = json.loads(github.run("gh", "api", f"{path}{joint}per_page=100&page={page}"))
        items = answer[key] if key else answer
        found += items
        if len(items) < 100:
            return found
        page += 1


def when(text: str) -> datetime:
    return datetime.fromisoformat(text)


def login(item: dict) -> str | None:
    return (item.get("user") or item.get("author") or {}).get("login")


# --- The owner's answer ------------------------------------------------------


def answer(repo: str, comments: list[dict]) -> str | None:
    """What the owner answered to the question under the change: "yes", "no" or nothing yet.

    Only the owner's own reaction counts, because anybody can react in a public repository. The
    question can come more than once, and the newest answer wins.
    """
    for comment in reversed(comments):
        if QUESTION not in comment["body"] or not login(comment).endswith("[bot]"):
            continue
        reactions = pages(f"repos/{repo}/issues/comments/{comment['id']}/reactions")
        given = {r["content"] for r in reactions if login(r) == SETTINGS.owner}
        if "-1" in given:  # A problem that shows up later counts more than an earlier yes.
            return "no"
        if "+1" in given:
            return "yes"
    return None


def unanswered(repo: str, worker: str) -> list[int]:
    """The newest merged changes that still have the question open."""
    recent = f"repos/{repo}/pulls?state=closed&base=main&sort=updated&direction=desc&per_page=30"
    found = []
    for pull in json.loads(github.run("gh", "api", recent)):
        if not pull["merged_at"] or login(pull) != worker:
            continue
        comments = pages(f"repos/{repo}/issues/{pull['number']}/comments")
        if any(QUESTION in c["body"] for c in comments) and not answer(repo, comments):
            found.append(pull["number"])
        if len(found) == REMIND:
            break
    return found


# --- What GitHub knows -------------------------------------------------------


def kind(branch: str, files: list[str]) -> str:
    """What sort of change it is. Its files decide, not its title and not who asked for it."""
    if branch.startswith("dependency-factory/"):
        return "routine update"
    if all(VERSIONS.search(file) for file in files):
        return "versions only"
    if all(SAFE.search(file) for file in files):
        return "tests and docs"
    return "upgrade with code" if any(VERSIONS.search(file) for file in files) else "code"


def read_runs(repo: str) -> list[dict]:
    """Each try of a task: what it cost, how often the worker went back, and how it ended."""

    def read_run(run: dict) -> list[dict]:
        tries = []
        jobs = pages(f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=all", "jobs")
        for attempt in sorted({job["run_attempt"] for job in jobs}):
            own = [job for job in jobs if job["run_attempt"] == attempt]
            log = "\n".join(read_log(repo, job["id"]) for job in own)
            tries.append(
                {
                    "title": run["display_title"],
                    "link": run["html_url"],
                    "branch": f"factory-agent/{run['id']}-{attempt}",
                    "at": min(job["started_at"] for job in own),
                    **read_try(log),
                }
            )
        return tries

    runs = [
        run
        for run in pages(f"repos/{repo}/actions/workflows/{github.AGENT}/runs", "workflow_runs")
        if run["status"] == "completed" and run["conclusion"] not in github.NEVER_RAN
    ]
    return [one for tries in at_once(read_run, runs) for one in tries]


def at_once(do, items: list) -> list:
    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(do, items))


def read_log(repo: str, job: int) -> str:
    try:
        return github.run("gh", "api", f"repos/{repo}/actions/jobs/{job}/logs")
    except FactoryError:
        return ""  # GitHub deletes a log after 90 days, or sooner if the repository says so.


def read_try(log: str) -> dict:
    # Without the time at the start of each line. A task's own text can hold any line, but it
    # comes before the first agent starts.
    lines = [line.partition(" ")[2] for line in log.splitlines()]
    start = next((i for i, line in enumerate(lines) if " work" in line and "/sessions/" in line), 0)
    lines = lines[start:]
    paid, on_plan, known, on_codex = 0, 0, False, False  # in cents
    for line in lines:
        if line.startswith("The reviewer is at work"):
            on_codex = "on Codex" in line
        if not (found := COST.match(line)):
            continue
        cents, known = round(float(found[1]) * 100), True
        if "Claude plan" in line:
            on_plan += cents
        elif line.startswith("The reviewer") and on_codex and (paid + cents) % 100 == 0:
            # OpenAI did not say what it cost. Then codex.py counts all that was left for the task,
            # which is no price. It shows as a sum of whole dollars.
            known = False
            break
        else:
            paid += cents
    # An agent's words can follow a line of ours, but never start one.
    ended = [found[1] for line in lines if (found := STOPPED.match(line))]
    pull = [
        found[1] for line in lines if (found := re.match(r"Its pull request: \S+/(\d+)$", line))
    ]
    why = ended[-1] if ended else None
    end = "nothing to do" if any(line.startswith("Nothing to do:") for line in lines) else "done"
    if why:
        end = "the factory broke" if BROKE.match(why) else "stopped early"
    return {
        "known": known,
        "dollars": paid / 100,
        "on_plan": on_plan / 100,
        "fixes": max(sum(line.startswith("The worker stopped") for line in lines) - 1, 0),
        "pull": int(pull[-1]) if pull else None,
        "end": end,
        "why": why,
    }


def read_pull(repo: str, pull: dict, tries: list[dict]) -> dict:
    number, path = pull["number"], f"repos/{repo}/pulls/{pull['number']}"
    branch, worker = pull["head"]["ref"], login(pull)
    files = [file["filename"] for file in pages(f"{path}/files")]
    comments = pages(f"repos/{repo}/issues/{number}/comments")
    reviews = [r for r in pages(f"{path}/reviews") if login(r) not in (worker, None)]
    by_bot = [r for r in reviews if login(r).endswith("[bot]")]
    commits = pages(f"{path}/commits")
    own = [t for t in tries if number == t["pull"] or branch == t["branch"]]
    # When the agents handed it over: with their last comment, or else when it was opened.
    asked = [c["created_at"] for c in comments if login(c) == login_of_reviewer(by_bot)]
    # An update with main changes nothing about the work.
    edits = [c for c in commits if login(c) == SETTINGS.owner and len(c["parents"]) == 1]
    words = [
        item
        for item in (*comments, *pages(f"{path}/comments"), *reviews)
        if login(item) == SETTINGS.owner and item["body"]
    ]
    end = pull["merged_at"] or pull["closed_at"]
    ready = asked[-1] if asked else pull["created_at"]
    return {
        "number": number,
        "title": pull["title"].split("; ")[0],
        "link": pull["html_url"],
        "kind": kind(branch, files),
        "outcome": "merged" if pull["merged_at"] else "closed" if end else "open",
        "merged_at": pull["merged_at"],
        "commit": pull["merge_commit_sha"] if pull["merged_at"] else None,
        "by_factory": bool(by_bot) and merged_by(repo, pull) == login_of_reviewer(by_bot),
        "tries": len(own),
        "fixes": sum(t["fixes"] for t in own),
        # GitHub turns an approval into DISMISSED when a newer commit comes.
        "asked_for_changes": sum(r["state"] == "CHANGES_REQUESTED" for r in by_bot),
        "approved": bool(by_bot) and by_bot[-1]["state"] in ("APPROVED", "DISMISSED"),
        "owner_edits": len(edits),
        "owner_words": len(words),
        "hours_waited": round((when(end) - when(ready)).total_seconds() / 3600, 1) if end else None,
        "dollars": round(sum(t["dollars"] for t in own), 2),
        "on_plan": round(sum(t["on_plan"] for t in own), 2),
        "proof": proof(pull["body"] or ""),
        "answer": answer(repo, comments),
    }


def login_of_reviewer(reviews: list[dict]) -> str | None:
    return login(reviews[-1]) if reviews else None


def merged_by(repo: str, pull: dict) -> str | None:
    if not pull["merged_at"]:
        return None
    whole = json.loads(github.run("gh", "api", f"repos/{repo}/pulls/{pull['number']}"))
    return (whole["merged_by"] or {}).get("login")


def proof(text: str) -> list[str]:
    """What the text of the pull request offers. It finds the words, and cannot judge them."""
    looks = {
        "a test that fails without the change": r"fail\w*[^.\n]{0,60}\bwithout (the|this|my) "
        r"(change|fix)|without the (fix|change),? [^.\n]{0,40}fail",
        "what was not checked": r"not check|did not (run|check|test)",
    }
    return [name for name, words in looks.items() if re.search(words, text, re.IGNORECASE)]


# --- What happened after the merge -------------------------------------------


def failed_on_main(repo: str, commit: str) -> list[str]:
    """What failed for this commit on main: a workflow, or the deploy of a service."""
    runs = pages(f"repos/{repo}/actions/runs?head_sha={commit}&event=push", "workflow_runs")
    status = json.loads(github.run("gh", "api", f"repos/{repo}/commits/{commit}/status"))
    failed = [run["name"] for run in runs if run["conclusion"] in ("failure", "timed_out")]
    deploys = [s for s in status["statuses"] if s["context"] in SETTINGS.deploys]
    return failed + [s["context"] for s in deploys if s["state"] in ("failure", "error")]


def changed_later(commit: str, merged_at: str) -> list[dict]:
    """The later commits on main that rewrote or removed lines of this one, within DAYS.

    That is a hint and no verdict, because the next feature can touch the same line. Lockfiles are
    left out, because every update rewrites them.
    """
    until = (when(merged_at) + timedelta(days=DAYS)).isoformat()
    git = ("git", "-c", "core.quotePath=false")
    files = github.run(*git, "diff", "--name-only", f"{commit}^", commit).splitlines()
    files = [file for file in files if not LOCKS.search(file)]
    if not files:
        return []
    log = ("log", "--reverse", "--no-merges", f"--until={until}", "--format=%H %s")
    later = github.run(*git, *log, f"{commit}..origin/main", "--", *files).splitlines()
    return [
        {"commit": sha[:8], "title": title, "repair": bool(REPAIR.search(title))}
        for sha, _, title in (line.partition(" ") for line in later)
        if any(rewrites(sha, commit, file) for file in files)
    ]


def rewrites(later: str, commit: str, file: str) -> bool:
    """Whether a commit removes or replaces a line of this file that the earlier one wrote."""
    diff = github.run("git", "diff", "--no-renames", "-U0", f"{later}^", later, "--", file)
    old = re.findall(r"^@@ -(\d+)(?:,(\d+))? ", diff, re.MULTILINE)
    ranges = [f"-L{start},+{count or 1}" for start, count in old if count != "0"]
    if not ranges:
        return False
    blame = ("git", "blame", "-l", "-s", "--abbrev=40", *ranges, f"{later}^", "--", file)
    return any(line.lstrip("^").startswith(commit) for line in github.run(*blame).splitlines())


def has_history(commit: str) -> bool:
    """A shallow clone would blame the wrong commit."""
    look = ("git", "merge-base", "--is-ancestor", f"{commit}^", "origin/main")
    return subprocess.run(look, capture_output=True).returncode == 0


# --- The report --------------------------------------------------------------


def collect(repo: str) -> dict:
    pulls = [
        pull
        for pull in pages(f"repos/{repo}/pulls?state=all&base=main")
        if re.match(r"(factory-agent|dependency-factory)/", pull["head"]["ref"])
        and login(pull).endswith("[bot]")
        and (pull["head"]["repo"] or {}).get("full_name") == pull["base"]["repo"]["full_name"]
    ]
    merged = [pull["merge_commit_sha"] for pull in pulls if pull["merged_at"]]
    if not all(has_history(commit) for commit in merged):
        raise FactoryError(
            "this clone lacks part of the history. Run `git fetch --unshallow origin main`, or "
            "`git fetch origin main` if the clone is complete"
        )
    tries = read_runs(repo)
    found = at_once(lambda pull: read_pull(repo, pull, tries), pulls)
    now = datetime.now(UTC)
    for pull in found:
        if pull["outcome"] == "merged":
            pull["failed_on_main"] = failed_on_main(repo, pull["commit"])
            pull["changed_later"] = changed_later(pull["commit"], pull["merged_at"])
            pull["watched"] = now - when(pull["merged_at"]) >= timedelta(days=DAYS)
            pull["clean"] = pull["approved"] and not pull["owner_edits"] and pull["tries"] <= 1
    return {"repo": repo, "at": now.isoformat(timespec="minutes"), "pulls": found, "tries": tries}


def table(head: list[str], rows: list[list]) -> str:
    def line(cells) -> str:
        return "| " + " | ".join(str(cell).replace("|", "\\|") for cell in cells) + " |"

    return "\n".join([line(head), line(["---"] * len(head)), *map(line, rows)])


def share(part: int, whole: int) -> str:
    """A count, never a percentage: with this few changes, one more would move it a lot."""
    return f"{part} of {whole}"


def report(facts: dict) -> str:
    pulls, tries = facts["pulls"], facts["tries"]
    merged = [pull for pull in pulls if pull["outcome"] == "merged"]
    ends = Counter(t["end"] for t in tries)
    waits = [pull["hours_waited"] for pull in merged if not pull["by_factory"]]
    unknown = sum(not t["known"] for t in tries)
    rows = [
        ["Pull requests", f"{len(pulls)}: " + count(p["outcome"] for p in pulls)],
        ["Runs of the agents", f"{len(tries)}: " + count(t["end"] for t in tries)],
        ["Merged cleanly", share(sum(p["clean"] for p in merged), len(merged))],
        [
            "Merged without a reviewer's approval",
            share(sum(not p["approved"] for p in merged), len(merged)),
        ],
        ["Merged by the factory itself", share(sum(p["by_factory"] for p in merged), len(merged))],
        ["Went back to the worker", f"{sum(t['fixes'] for t in tries)} times"],
        [
            "Waited for the owner",
            f"{statistics.median(waits):.1f} hours (median)" if waits else "-",
        ],
        [
            "Failed on main after the merge",
            share(sum(bool(p["failed_on_main"]) for p in merged), len(merged)),
        ],
        [
            f"Lines changed again within {DAYS} days",
            share(sum(bool(p["changed_later"]) for p in merged), len(merged))
            + f", {sum(is_repaired(p) for p in merged)} by a commit that sounds like a repair",
        ],
        [
            f"Merged less than {DAYS} days ago",
            share(sum(not p["watched"] for p in merged), len(merged)),
        ],
        [
            "Cost",
            f"${sum(t['dollars'] for t in tries):.2f}, and up to "
            f"${sum(t['on_plan'] for t in tries):.2f} more from a Claude plan"
            + (f". {unknown} runs do not say all of theirs" if unknown else ""),
        ],
        ["Answered by the owner", share(sum(p["answer"] is not None for p in merged), len(merged))],
    ]
    parts = [
        f"# How the factory does in {facts['repo']}",
        f"{facts['at']}. What the numbers mean: docs/scorecard.md",
        table(["Measure", "Result"], rows),
        "## Each kind of change",
        by_kind(merged),
        "## Each pull request",
        table(
            [
                *(
                    "Pull request",
                    "Kind",
                    "Ended",
                    "Runs",
                    "Sent back",
                    "Approved",
                    "Owner's edits",
                ),
                *("Waited", "Cost", "Proof", "Failed on main", "Changed again", "Answer"),
            ],
            [row(pull) for pull in pulls],
        ),
    ]
    broken = [f"- [{t['title']}]({t['link']}): {t['why'][:200]}" for t in tries if t["why"]]
    if ends["the factory broke"] or ends["stopped early"]:
        parts += ["## Runs that stopped", "\n".join(broken)]
    return "\n\n".join(parts)


def count(names) -> str:
    return ", ".join(f"{number} {name}" for name, number in Counter(names).most_common()) or "none"


def is_repaired(pull: dict) -> bool:
    return any(item["repair"] for item in pull["changed_later"])


def by_kind(merged: list[dict]) -> str:
    kinds = defaultdict(list)
    for pull in merged:
        kinds[pull["kind"]].append(pull)
    rows = [
        [
            name,
            len(found),
            sum(p["clean"] for p in found),
            sum(p["answer"] == "yes" for p in found),
            sum(p["answer"] == "no" for p in found),
            sum(is_repaired(p) or bool(p["failed_on_main"]) for p in found),
            sum(p["watched"] for p in found),
        ]
        for name, found in sorted(kinds.items())
    ]
    head = ["Kind", "Merged", "Cleanly", "Answer yes", "Answer no", "Trouble after"]
    return table([*head, f"Watched for {DAYS} days"], rows)


def row(pull: dict) -> list:
    later = pull.get("changed_later") or []
    cost = f"${pull['dollars']:.2f}" + (f" + ${pull['on_plan']:.2f} plan" * bool(pull["on_plan"]))
    return [
        f"[{pull['number']}]({pull['link']}) {pull['title']}",
        pull["kind"],
        pull["outcome"] + " by the factory" * pull["by_factory"],
        pull["tries"],
        pull["fixes"],
        "yes" if pull["approved"] else "no",
        pull["owner_edits"],
        "-" if pull["hours_waited"] is None else f"{pull['hours_waited']} h",
        cost,
        "; ".join(pull["proof"]) or "-",
        "; ".join(pull.get("failed_on_main") or []) or "-",
        "; ".join(f"{item['commit']} {item['title']}" for item in later) or "-",
        pull["answer"] or "-",
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Show how well the factory does here.")
    parser.add_argument("--json", action="store_true", help="print the facts and no report")
    wanted = parser.parse_args()
    origin = github.run("git", "remote", "get-url", "origin")
    repo = re.search(r"([\w.-]+/[\w.-]+?)(\.git)?/?$", origin)[1]
    try:
        facts = collect(repo)
    except FactoryError as error:
        raise SystemExit(f"No report: {error}")
    print(json.dumps(facts, indent=2) if wanted.json else report(facts))


if __name__ == "__main__":
    main()
