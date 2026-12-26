#!/usr/bin/env python3
"""Give an issue to the factory's agents once the owner puts the label on it.

Only an issue that the owner wrote and labelled counts. In a public repository, anybody can open an
issue, and its text would become the agents' instructions. So nothing here reads the comments
either. docs/issue_task.md says more.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import github
from settings import SETTINGS

LABEL = "factory"  # the workflow names it too
MAX_TEXT = 50_000  # GitHub starts no run with more than about 65,000 characters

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
        return "The agents are off in this repository (`FACTORY_AGENTS`), so nothing started."
    return None


def main() -> None:
    # The event has the text as it was when the label came, so a later edit changes nothing.
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    issue, repo = event["issue"], os.environ["GITHUB_REPOSITORY"]
    number = issue["number"]
    said = refusal(issue, event["sender"]["login"])
    if not said:
        text = TASK.format(body=issue["body"] or issue["title"], number=number)
        # Like a task that the owner starts by hand, it waits for the one before it, and for no
        # open pull request.
        github.start_agent(repo, issue["title"], text)
        runs = f"{os.environ['GITHUB_SERVER_URL']}/{repo}/actions/workflows/{github.AGENT}"
        said = (
            f"The agents have this now. [The run]({runs}) has the title of this issue. It ends "
            "with a pull request, or with the reason in the issue “Software factory needs help”. "
            f"To try again, add the label `{LABEL}` again."
        )
    github.report(said)
    path = f"repos/{repo}/issues/{number}"
    github.run("gh", "api", f"{path}/comments", "-f", f"body={said}")
    # Without the label, adding it again is a new start.
    github.run("gh", "api", "-X", "DELETE", f"{path}/labels/{LABEL}")


if __name__ == "__main__":
    main()
