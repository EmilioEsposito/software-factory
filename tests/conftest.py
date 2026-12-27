"""The tests run in `example`, as the programs run in the repository that they look after."""

import os
from pathlib import Path

import pytest


def pytest_collection():
    # Before any module is imported, because `settings` reads the file of the current folder. Not
    # earlier, because pytest-xdist starts its workers in that folder, too.
    os.chdir(Path(__file__).parents[1] / "example")


@pytest.fixture(autouse=True)
def a_task_costs_five_dollars(monkeypatch):
    """Keep the real limit out of the tests, so that raising it changes none of them."""
    from light_factory import agent_task  # not at the top, for the same reason as above

    monkeypatch.setattr(agent_task, "MAX_DOLLARS", 5)
