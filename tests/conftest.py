"""The tests run in `example`, as the programs run in the repository that they look after."""

import os
from pathlib import Path


def pytest_collection():
    # Before any module is imported, because `settings` reads the file of the current folder. Not
    # earlier, because pytest-xdist starts its workers in that folder, too.
    os.chdir(Path(__file__).parents[1] / "example")
