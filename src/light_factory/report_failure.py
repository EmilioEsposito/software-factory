#!/usr/bin/env python3
"""Tell the owner that a task of the agents failed: the last step of its job.

It is a program of its own, because a mistake in the settings stops `agent_task.py` before its
first line. So nothing here may need the settings.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github, needs_help, settings


def main() -> None:
    reason = os.environ["REASON"]
    if not reason:  # `agent_task.py` gives one, unless it could not even start.
        reason = "the run stopped early"
        try:
            settings.load()
        except settings.FactoryError as error:
            reason = github.explain(error)
    about = os.environ["TITLE"], os.environ["TASK"]
    needs_help.task_stopped(os.environ["GITHUB_REPOSITORY"], *about, reason, os.environ["MODEL"])


if __name__ == "__main__":
    main()
