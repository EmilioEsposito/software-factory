#!/usr/bin/env python3
"""Give an issue to the factory's agents once the owner puts the label on it, or try again.

Only an issue that the owner wrote and labelled counts. In a public repository, anybody can open an
issue, and its text would become the agents' instructions. So nothing here reads the comments
either. docs/issue_task.md says more.

The one comment that counts is the owner's `retry`, on an issue of needs_help.py. It starts again what
is stuck there, with what the owner wrote after that word.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, needs_help, triage
from shared.settings import SETTINGS
from triggers import errors

LABEL = "factory"  # the workflow names it too
MAX_TEXT = 50_000  # GitHub starts no run with more than about 65,000 characters
MAX_TASK = 60_000  # with our own words and the owner's
OFF = "The agents are off in this repository (`FACTORY_AGENTS`), so nothing started."

TASK = """\
{body}

# About this task

This is issue #{number}. The owner of the repository wrote it, and you cannot open it. If it says
anything about an image, a comment or another page, that is not here either.

- If your change does all that the issue asks for, put `Closes #{number}` on a line of its own in
  the text of the pull request.
- If the issue has several parts that do not belong in one pull request, do the first one that is
  not done yet. Then write `Part of #{number}` instead, and say what is left.
- Part of it can be done already, because an issue can be old. Look at the code first.
- If the issue needs a decision that it does not make, do not guess. Push nothing, and say what the
  owner has to decide.
"""


def refusal(issue: dict, sender: str) -> str | None:
    """Why the agents do not get this issue."""
    owner = SETTINGS.owner
    if issue["user"]["login"] != owner:
        return (
            f"The agents take only issues that {owner} wrote, because the text becomes their "
            "instructions. To go on, write what should happen in a new issue and label that one."
        )
    if sender != owner:
        return f"Only {owner} can give an issue to the agents, by adding the label."
    if len(issue["body"] or "") > MAX_TEXT:
        return f"This issue has more than {MAX_TEXT} characters, which is too long for one task."
    if os.environ.get("AGENT_IS_ON") != "true":
        return OFF
    return None


def retry(event: dict, repo: str) -> None:
    """Start again what is stuck, with what the owner says about it."""
    issue, sender = event["issue"], event["sender"]["login"]
    found = re.match(r"\s*retry\b[\s:,.]*(.*)", event["comment"]["body"], re.I | re.S)
    if not (found and issue["title"].startswith(needs_help.START)):
        github.tell("This comment asks for no retry")
        return
    if sender != SETTINGS.owner:  # No answer, because in a public repository anybody can comment.
        github.tell("Nothing started", f"Only {SETTINGS.owner} can ask for a retry.")
        return
    number, words = issue["number"], found[1].strip()
    said, done = again(repo, needs_help.state(repo, issue), words)
    github.tell(f"{'Trying again' if done else 'Nothing started'}: issue #{number}", said)
    if not done:
        needs_help.comment(repo, number, said)
        return
    needs_help.comment(repo, number, f"{said}\n\n{needs_help.RETRIED}")
    if issue["state"] == "closed":
        github.run("gh", "api", "-X", "PATCH", f"repos/{repo}/issues/{number}", "-f", "state=open")
    needs_help.unassign(repo, number, SETTINGS.owner)  # It waits for the agents now.


def again(repo: str, state: dict | None, words: str) -> tuple[str, bool]:
    """Start it, and return what to answer and whether it started."""
    if not state:
        return "There is nothing to try again here. The text above says what you can do.", False
    if state.get("updates"):
        github.run("gh", "workflow", "run", github.UPDATES, "--repo", repo, "--ref", "main")
        unread = " It uses no AI, so nobody reads the rest of your comment." if words else ""
        return f"[The check]({github.link_to(repo, github.UPDATES)}) runs again now.{unread}", True
    if os.environ.get("AGENT_IS_ON") != "true":
        return OFF, False
    if name := state.get("error"):
        title, task = f"{triage.AGAIN}{name}", errors.task_about(state["facts"])
    else:
        title, task = state["title"], state["task"]
    if title.startswith(triage.TASK) and not triage.Record(repo).of_task(title):
        return "A later check has these errors now, so there is nothing to try again here.", False
    if words:
        task += f"\n\n# What the owner of the repository says about it\n\n{words}\n"
    if len(task) > MAX_TASK:
        return "This is too long for one task. Say it in fewer words.", False
    link = github.start_agent(repo, title, task, state.get("model", ""))
    return (
        f"The agents [try again]({link}) now. You hear from them here "
        "if they need you, or on a pull request.",
        True,
    )


def main() -> None:
    # The event has the text as it was when the label came, so a later edit changes nothing.
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if "comment" in event:
        retry(event, os.environ["GITHUB_REPOSITORY"])
        return
    issue, repo = event["issue"], os.environ["GITHUB_REPOSITORY"]
    number = issue["number"]
    said, link = refusal(issue, event["sender"]["login"]), None
    if not said:
        text = TASK.format(body=issue["body"] or issue["title"], number=number)
        # Like a task that the owner starts by hand, it waits for the one before it, and for no
        # open pull request.
        link = github.start_agent(repo, issue["title"], text)
        said = (
            f"The agents have this now. [The run]({link}) ends with a pull request, or with an issue "
            f"“{needs_help.START}…” that says why not. To try again, add the label `{LABEL}` again."
        )
    if link:
        github.tell(f"Started the agent on issue #{number}", github.linked(github.RUN, link))
    else:
        github.tell(f"No agent started for issue #{number}", said)
    path = f"repos/{repo}/issues/{number}"
    github.run("gh", "api", f"{path}/comments", "-f", f"body={said}")
    # Without the label, adding it again is a new start.
    github.run("gh", "api", "-X", "DELETE", f"{path}/labels/{LABEL}")


if __name__ == "__main__":
    main()
