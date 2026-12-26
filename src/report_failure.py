#!/usr/bin/env python3
"""Tell the owner that a task of the agents failed: the last step of its job.

It is a program of its own, because a mistake in the settings stops `factory_agent.py` before its
first line. So nothing here may need the settings.
"""

import os

import github
import settings


def main() -> None:
    reason = os.environ["REASON"]
    if not reason:  # `factory_agent.py` gives one, unless it could not even start.
        reason = "the run stopped early"
        try:
            settings.load()
        except settings.FactoryError as error:
            reason = github.explain(error)
    repo, run_id = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"]
    github.ask_for_help(repo, run_id, f"{os.environ['TITLE']}: {reason}")


if __name__ == "__main__":
    main()
