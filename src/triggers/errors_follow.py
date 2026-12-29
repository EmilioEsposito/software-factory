#!/usr/bin/env python3
"""Follow the agent that `errors.py` started, until it has decided about the errors.

Everybody can read what this tells if the repository is public, so it says no more than the issue "Errors
from production". The words of the agent are in its session, which only the owner can open.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, triage
from shared.settings import FactoryError

MINUTES = 30  # A machine waits meanwhile. An agent that fixes something can need hours.


class Follower:
    """One task, and what is known about it so far."""

    def __init__(self, repo: str, title: str, run: str):
        self.repo, self.title, self.run = repo, title, run
        self.errors, self.issue = [], None

    def look(self) -> str | None:
        """What became of the task, or None while the agent is at work."""
        # First the run and then the issue, because the agent writes there before its run ends.
        path = f"repos/{self.repo}/actions/runs/{self.run.rpartition('/')[2]}"
        status = json.loads(github.run("gh", "api", path))["status"]
        record = triage.Record(self.repo)
        self.errors, self.issue = [*record.of_task(self.title).values()], record.link
        if any(error.get("verdict") for error in self.errors):
            return f"Decided: {triage.decided(self.errors)}"
        return "The agent stopped before it decided" if status == "completed" else None

    def follow(self) -> str:
        """Wait for the decisions, and return them on one line."""
        print(f"Waiting for {self.run}", flush=True)
        try:
            decided = github.wait_for(self.look, minutes=MINUTES)
        except FactoryError as error:  # The agent goes on without us.
            print(github.explain(error), flush=True)
            return "GitHub did not say what the agent decided"
        return decided or f"The agent is still at work after {MINUTES} minutes"

    def story(self) -> list[str]:
        session = next((e["session"] for e in self.errors if e.get("session")), None)
        links = (
            (github.SESSION, session),
            (github.RUN, self.run),
            ("All decisions so far", self.issue),
        )
        return triage.told(self.errors) + [github.linked(*one) for one in links if one[1]]


def main() -> None:
    repo, answer = os.environ["GITHUB_REPOSITORY"], os.environ["ANSWER"]
    if not answer:
        return  # The check failed, and its own log says why.
    follower = Follower(repo, os.environ["TASK"], os.environ["RUN"])
    if follower.run:
        result = follower.follow()
    else:
        result, follower.issue = "Nothing to decide", triage.Record(repo).link
    github.tell(result, answer, *follower.story())


if __name__ == "__main__":
    main()
