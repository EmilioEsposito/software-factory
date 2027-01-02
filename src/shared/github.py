"""What every part of the factory does with Git and GitHub, also to reach the agents or the owner."""

from __future__ import annotations

import json
import os
import re
import subprocess
import textwrap
import time
import traceback
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shared import settings
from shared.settings import FactoryError

# The workflows that a program starts or looks up.
AGENT, UPDATES = "factory-agent-task.yml", "factory-dependencies.yml"
# GitHub keeps the runs from before 2026-12-28 under the name that the file had then. The scorecard
# reads the last 90 days, so this can go in April 2027.
AGENT_BEFORE = "factory_agent.yml"
# What the links are called that a run tells
RUN = "The agent's run"
SESSION = "What the agent says, only for the owner"
SCANNER = "github-advanced-security"  # the app that reports what CodeQL found
MAX_PULLS = 5  # how many pull requests of the agent may wait for the owner
FULL = f"{MAX_PULLS} pull requests of the agents are open, which is the limit"
# GitHub ended these runs before their first job, for example because the agents were switched off.
NEVER_RAN = ("skipped", "startup_failure")


def run(*command: str, cwd: Path | None = None, env: dict | None = None) -> str:
    result = subprocess.run(
        command, cwd=cwd, env={**os.environ, **(env or {})}, text=True, capture_output=True
    )
    if result.returncode:
        tail = (result.stderr.strip() or result.stdout.strip())[-1500:]
        raise FactoryError(f"`{' '.join(command[:3])}` failed: {tail}")
    return result.stdout.strip()


def as_bot(token: str, *command: str) -> str:
    """Act as one of our two GitHub Apps. CI does not count for what the workflow token does."""
    return run(*command, env={"GH_TOKEN": token})


def wait_for(check, minutes: int, every: int = 20):
    """Ask until there is an answer. An error counts only if it is still there at the end."""
    deadline, failed = time.monotonic() + minutes * 60, None
    while time.monotonic() < deadline:
        try:
            if (answer := check()) is not None:
                return answer
            failed = None
        except FactoryError as error:
            failed = error
        time.sleep(every)
    if failed:
        raise failed
    return None


def report(text: str) -> None:
    print(text, flush=True)
    summarize(text)


def summarize(text: str) -> None:
    """Only on the page of the run, not in the log, which is all that GitHub's phone app shows."""
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as summary:
            summary.write(text + "\n\n")


def explain(error: Exception) -> str:
    """Why a run stopped, on one line, so that text from a lockfile cannot start a line of a log.

    A mistake in our own code says little without its kind and its place.
    """
    said = " ".join(str(error).split())
    if isinstance(error, FactoryError):
        return said
    ours = Path(__file__).resolve().parents[1]
    frames = traceback.extract_tb(error.__traceback__)
    place = next((f for f in reversed(frames) if ours in Path(f.filename).resolve().parents), None)
    where = f" at {Path(place.filename).name}:{place.lineno}" if place else ""
    return f"{type(error).__name__}{where}: {said}"


# --- From a commit to production ---------------------------------------------


def main_commit() -> str:
    return run("git", "ls-remote", "origin", "refs/heads/main").split()[0]


def finished_tests(repo: str, sha: str) -> dict | None:
    """Wait for the Tests run that the pull request started on this commit, and return it."""
    url = f"repos/{repo}/actions/workflows/tests.yml/runs?head_sha={sha}&event=pull_request"

    def finished():
        runs = json.loads(run("gh", "api", url))["workflow_runs"]
        return runs[0] if runs and runs[0]["status"] == "completed" else None

    done = wait_for(finished, minutes=45)
    if done:
        print(f"Tests: {done['conclusion']} {done['html_url']}", flush=True)
    return done


def code_scan(repo: str, sha: str) -> tuple[dict | None, list[dict]] | None:
    """Wait for CodeQL on this commit, and return its result and what it found.

    The jobs "Analyze (python)" and so on scan the code. Then GitHub adds the check "CodeQL", which fails
    from the severity on that the repository's settings name. None if the repository has no CodeQL. The
    result is None if it has, but there is none.

    The check is there and "completed" as soon as the first job is done. Until the last one is, it is
    neutral and its title says "2 configurations not found".
    """
    url = f"repos/{repo}/commits/{sha}/check-runs?per_page=100"

    def read():
        pages = run("gh", "api", "--paginate", url, "-q", ".check_runs[]").splitlines()
        runs = [json.loads(line) for line in pages]
        result = [r for r in runs if r["name"] == "CodeQL" and r["app"]["slug"] == SCANNER]
        return result, [r for r in runs if r["name"].startswith("Analyze (")]

    def scanned():
        result, jobs = read()
        return all(r["status"] == "completed" for r in result + jobs) or None

    def reported():
        result, _ = read()
        if not result or result[0]["status"] != "completed":
            return None
        early = re.search(r"configurations? not found", result[0]["output"]["title"] or "")
        return None if early else result[0]

    result, jobs = wait_for(read, minutes=2)
    if not result and not jobs:
        return None
    wait_for(scanned, minutes=30)
    if not (done := wait_for(reported, minutes=3)):  # It can come a moment after the jobs.
        return None, []
    print(f"CodeQL: {done['conclusion']} {done['html_url']}", flush=True)
    found = f"repos/{repo}/check-runs/{done['id']}/annotations?per_page=100"
    return done, json.loads(run("gh", "api", found))


def merge(repo: str, pull: str, sha: str, subject: str, body: str, token: str) -> str:
    """Squash the tested commit into main, and return the new commit there.

    GitHub refuses it if main conflicts with it, or if the branch has another commit by now.
    """
    number = pull.rsplit("/", 1)[1]
    path = f"repos/{repo}/pulls/{number}"
    exact = ("-f", "merge_method=squash", "-f", f"sha={sha}")
    text = ("-f", f"commit_title={subject} (#{number})", "-f", f"commit_message={body}")

    def merged():
        found = json.loads(run("gh", "api", path))
        if found["merged"]:  # The last try worked, and only its answer got lost.
            return found["merge_commit_sha"]
        put = ("gh", "api", "-X", "PUT", f"{path}/merge", *exact, *text)
        return json.loads(as_bot(token, *put))["sha"]

    return wait_for(merged, minutes=2)  # GitHub can need a moment to count finished checks.


def landed(pull: str) -> str:
    return f"{'Merged and deployed' if settings.SETTINGS.deploys else 'Merged'} {pull}"


def deployed(repo: str, sha: str) -> str:
    """Wait until each production service has a status for this commit. Railway sets one."""

    def reported():
        status = json.loads(run("gh", "api", f"repos/{repo}/commits/{sha}/status"))
        states = {item["context"]: item["state"] for item in status["statuses"]}
        if all(states.get(name) == "success" for name in settings.SETTINGS.deploys):
            return "succeeded"
        if any(states.get(name) in ("failure", "error") for name in settings.SETTINGS.deploys):
            # Railway also reports an error here when a newer push cancels this deploy.
            return "succeeded" if main_commit() != sha else "failed"
        return None

    return wait_for(reported, minutes=25) or "was not reported within 25 minutes"


def failed_on_main(repo: str, sha: str) -> list[str] | None:
    """Wait for the workflows that this commit started on main, and return the ones that failed."""
    url = f"repos/{repo}/actions/runs?branch=main&event=push&head_sha={sha}&per_page=100"
    # A newer push can cancel a run, which says nothing about this commit.
    fine = ("success", "neutral", "skipped", "cancelled")

    def finished():
        runs = json.loads(run("gh", "api", url))["workflow_runs"]
        if not runs or any(entry["status"] != "completed" for entry in runs):
            return None
        return [
            f"{entry['name']} ({entry['html_url']})"
            for entry in runs
            if entry["conclusion"] not in fine
        ]

    return wait_for(finished, minutes=25)


def watch_main(repo: str, pull: str, sha: str) -> None:
    """Wait for what a merge started, and raise an error if any of it failed.

    GitHub tells only whoever merged about a failed run on main, and here that is a bot.
    """
    wrong = []
    if (state := deployed(repo, sha)) != "succeeded":
        wrong.append(f"the production deploy {state}")
    failed = failed_on_main(repo, sha)
    if failed is None:
        wrong.append("the workflows on main did not finish within 25 minutes")
    elif failed:
        wrong.append(f"this failed on main: {', '.join(failed)}")
    if wrong:
        raise FactoryError(f"merged {pull}, but {' and '.join(wrong)}")


# --- The factory's workflows ------------------------------------------------


def output(**values: str) -> None:
    """For the next jobs of the run."""
    if not (path := os.environ.get("GITHUB_OUTPUT")):
        return
    with open(path, "a") as file:
        for name, value in values.items():
            end = f"end-{uuid.uuid4()}"  # which no value can contain
            file.write(f"{name}<<{end}\n{value}\n{end}\n" if "\n" in value else f"{name}={value}\n")


def tell(result: str, *story: str) -> None:
    """Say what happened, for the last job of the run.

    GitHub's phone app shows only the names of the jobs and their logs. So the last job of each of our
    workflows has the result as its name, and its only step prints the rest. Everybody can read both if the
    repository is public.
    """
    output(result=" ".join(result.replace("`", "").split()), story="\n\n".join((result, *story)))


def headline(text: str) -> str:
    """The first line of a report, short enough for the name of a job."""
    first = re.sub(r"https://\S+/pull/(\d+)", r"#\1", text.splitlines()[0]).replace("**", "")
    return textwrap.shorten(first, 100, placeholder=" …").rstrip(".:")


def linked(name: str, link: str) -> str:
    """A log shows a link only as text, so it gets a line of its own."""
    return f"{name}:\n{link}"


def link_to(repo: str, workflow: str) -> str:
    """The page with its runs."""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{repo}/actions/workflows/{workflow}"


def agent_runs(ask) -> list[dict]:
    """What `ask` finds for each name of the agents' workflow that GitHub knows here."""
    found, unknown = [], []
    for name in (AGENT, AGENT_BEFORE):
        try:
            found += ask(name)
        except FactoryError as error:
            if "HTTP 404" not in str(error):
                raise
            unknown.append(error)
    if len(unknown) == 2:
        raise unknown[0]
    return found


# --- The agents and the owner ------------------------------------------------


def is_upgrade(title: str) -> bool:
    """Whether a task, or its pull request, is one that `agent_task` made."""
    return title.startswith("Upgrade `")


def agents_now(repo: str) -> tuple[set[str], bool, list[str]]:
    """The tasks that the agents had this month, if one is at work, and their open pull requests."""
    # A stranger can give a branch in a fork any name, and a run that a pull request starts any
    # title. So only our own branches count, and only runs that somebody started on purpose.
    since = (datetime.now(UTC) - timedelta(days=30)).date()
    recent = ("--event", "workflow_dispatch", "--created", f">={since}")
    fields = ("--json", "displayTitle,status,conclusion", "--limit", "100")
    listing = ("gh", "run", "list", "--repo", repo, *recent, *fields, "--workflow")
    runs = agent_runs(lambda name: json.loads(run(*listing, name)))
    fields = ("--json", "title,headRefName,isCrossRepository", "--limit", "100")
    pulls = [
        pull["title"]
        for pull in json.loads(run("gh", "pr", "list", "--repo", repo, *fields))
        if pull["headRefName"].startswith("factory-agent/") and not pull["isCrossRepository"]
    ]
    had = {entry["displayTitle"] for entry in runs if entry["conclusion"] not in NEVER_RAN}
    return had, any(entry["status"] != "completed" for entry in runs), pulls


def ask_agent(repo: str, tasks: list[tuple[str, str]]) -> tuple[str, str] | None:
    """Start the agent on the first upgrade that it has not had this month, if it is free.

    Return the title and the link to the run.

    It is free when it is not running and has fewer than MAX_PULLS pull requests open. An upgrade
    also waits for the one before it, because both would change the same lockfiles.
    """
    if os.environ.get("AGENT_IS_ON") != "true" or not tasks:
        return None
    had, busy, pulls = agents_now(repo)
    waiting = [(title, task) for title, task in tasks if title not in had]
    if not waiting or busy or len(pulls) >= MAX_PULLS or any(is_upgrade(p) for p in pulls):
        return None  # The alert stays open on GitHub, so the owner needs no word about it.
    title, task = waiting[0]
    return title, start_agent(repo, title, task)


def no_room(repo: str) -> str | None:
    """Why the agents cannot take errors now, if so."""
    _, busy, pulls = agents_now(repo)
    if busy:
        return "an agent is at work"
    return FULL if len(pulls) >= MAX_PULLS else None


def start_agent(repo: str, title: str, task: str, model: str = "") -> str:
    """Start the agents' workflow, and return the link to its run."""
    texts = ("-f", f"title={title}", "-f", f"task={task}")
    if model:  # Only then, because an older copy of the workflow does not know it.
        texts += ("-f", f"model={model}")
    said = run("gh", "workflow", "run", AGENT, "--repo", repo, "--ref", "main", *texts)
    found = re.search(r"https://\S+/actions/runs/\d+", said)
    return found[0] if found else link_to(repo, AGENT)
