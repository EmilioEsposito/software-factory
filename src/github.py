"""What every part of the factory does with Git and GitHub, also to reach the agents or the owner."""

from __future__ import annotations

import json
import os
import subprocess
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path

import settings
from settings import FactoryError

AGENT = "factory_agent.yml"  # the workflow that gives a task to the agent
MAX_PULLS = 5  # how many pull requests of the agent may wait for the owner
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
    here = Path(__file__).resolve().parent
    frames = traceback.extract_tb(error.__traceback__)
    place = next((f for f in reversed(frames) if Path(f.filename).resolve().parent == here), None)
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


# --- The agents and the owner ------------------------------------------------


def is_upgrade(title: str) -> bool:
    """Whether a task, or its pull request, is one that `agent_task` made."""
    return title.startswith("Upgrade `")


def agents_now(repo: str) -> tuple[set[str], bool, list[str]]:
    """The tasks that the agents had this month, if one is at work, and their open pull requests."""
    # A stranger can give a branch in a fork any name, and a run that a pull request starts any
    # title. So only our own branches count, and only runs that somebody started on purpose.
    since = (datetime.now(UTC) - timedelta(days=30)).date()
    recent = ("--workflow", AGENT, "--event", "workflow_dispatch", "--created", f">={since}")
    fields = ("--json", "displayTitle,status,conclusion", "--limit", "100")
    runs = json.loads(run("gh", "run", "list", "--repo", repo, *recent, *fields))
    fields = ("--json", "title,headRefName,isCrossRepository", "--limit", "100")
    pulls = [
        pull["title"]
        for pull in json.loads(run("gh", "pr", "list", "--repo", repo, *fields))
        if pull["headRefName"].startswith("factory-agent/") and not pull["isCrossRepository"]
    ]
    had = {entry["displayTitle"] for entry in runs if entry["conclusion"] not in NEVER_RAN}
    return had, any(entry["status"] != "completed" for entry in runs), pulls


def ask_agent(repo: str, tasks: list[tuple[str, str]]) -> str | None:
    """Start the agent on the first upgrade that it has not had this month, if it is free.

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
    start_agent(repo, title, task)
    return title


def no_room(repo: str, errors: list[str], is_dry_run: bool) -> str | None:
    """Why the agents cannot take these errors now, if so.

    If too much waits for the owner, tell the owner, but not in a dry run.
    """
    _, busy, pulls = agents_now(repo)
    if busy:
        return "an agent is at work"
    if len(pulls) < MAX_PULLS:
        return None
    if not is_dry_run:
        why = f"waits until one of the agents' {MAX_PULLS} open pull requests is merged or closed"
        ask_for_help(repo, os.environ["GITHUB_RUN_ID"], *(f"{name} {why}" for name in errors))
    return f"{len(pulls)} pull requests of the agent are open, and the limit is {MAX_PULLS}"


def start_agent(repo: str, title: str, task: str) -> None:
    texts = ("-f", f"title={title}", "-f", f"task={task}")
    run("gh", "workflow", "run", AGENT, "--repo", repo, "--ref", "main", *texts)


def ask_for_help(repo: str, run_id: str, *reasons: str) -> None:
    """Keep one open issue, and write each reason in it once.

    GitHub sends no email about a run that another run started.
    """
    title = "Software factory needs help"
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    # A reason can quote a hostile lockfile, so it is short and cannot leave the code block.
    short = [reason.replace("`", "'")[:500] for reason in reasons]
    listed = ("--state", "open", "--author", "app/github-actions", "--search", f"{title} in:title")
    fields = ("--json", "number,body,comments")
    issues = json.loads(run("gh", "issue", "list", "--repo", repo, *listed, *fields))[:1]
    known = [text["body"] for issue in issues for text in (issue, *issue["comments"])]
    new = "\n".join(reason for reason in short if all(reason not in text for text in known))
    if not new:
        return
    body = f"```text\n{new}\n```\n\n{server}/{repo}/actions/runs/{run_id}"
    if issues:
        run("gh", "issue", "comment", str(issues[0]["number"]), "--repo", repo, "--body", body)
    else:
        create = ("gh", "issue", "create", "--repo", repo, "--title", title, "--body", body)
        owner = settings.owner()
        try:
            run(*create, *(("--assignee", owner) if owner else ()))
        except FactoryError:
            if not owner:
                raise
            run(*create)  # GitHub refuses the whole issue if it cannot assign that name.
