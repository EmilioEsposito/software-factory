"""What a repository tells the factory about itself: .github/software-factory/settings.toml.

Every program runs in the folder of that repository. The file needs each name below and may have no
other, because a typing error could otherwise switch off a rule without a word.
"""

import re
import tomllib
from dataclasses import MISSING, dataclass, field, fields, is_dataclass
from datetime import date
from pathlib import Path
from typing import get_args, get_origin

FOLDER = Path(".github/software-factory")


class FactoryError(Exception):
    """A package or run that must not land, with the reason to show."""


@dataclass
class Updates:
    python: list[str]  # the folders that have a pyproject.toml and a uv.lock
    tested_apps: list[str]  # the pnpm apps that CI builds and tests


@dataclass
class Hold:
    until: date
    reason: str


@dataclass
class Agents:
    worker: str  # its platform, or "platform/model"
    reviewer: str
    allowed_hosts: list[str]  # what both can reach besides npm, PyPI and the repository
    owner_packages: list[str]  # patterns for the packages that only the owner may change
    worker_keys: dict[str, list[str]]  # each key for tests, and the hosts that may get it
    # The MCP servers that the worker may ask besides GitHub's. It has a default only until each
    # repository has the line.
    worker_mcps: list[str] = field(default_factory=list)


@dataclass
class Errors:
    project: str  # in Logfire, with its organization
    services: list[str]
    folders: list[str]  # where our own code is


@dataclass
class Settings:
    owner: str  # the person on GitHub who decides about everything that waits
    deploys: list[str]  # the statuses that a commit on main gets once production has it
    updates: Updates
    holds: dict[str, Hold]  # the packages that stay on their version for now
    agents: Agents
    errors: Errors


def read(kind, value, where: str):
    """Check a value from the file against the type that it needs to have."""
    if is_dataclass(kind) and isinstance(value, dict):
        types = {f.name: f.type for f in fields(kind)}
        needed = {f.name for f in fields(kind) if f.default_factory is MISSING}
        if not needed <= value.keys() <= types.keys():
            raise FactoryError(f"{where} needs exactly these names: {', '.join(types)}")
        return kind(**{name: read(types[name], value[name], f"{where}, {name}") for name in value})
    if get_origin(kind) is dict and isinstance(value, dict):
        _, inner = get_args(kind)
        return {name: read(inner, item, f"{where}, {name}") for name, item in value.items()}
    if get_origin(kind) is list and isinstance(value, list):
        (inner,) = get_args(kind)
        return [read(inner, item, where) for item in value]
    if type(value) is not kind:
        raise FactoryError(f"{where} needs a {'table' if is_dataclass(kind) else kind.__name__}")
    return value


def load() -> Settings:
    path = FOLDER / "settings.toml"
    try:
        found = tomllib.loads(path.read_text())
    except (OSError, ValueError) as error:  # ValueError is also a mistake in the TOML
        raise FactoryError(f"{path} cannot be read: {error}")
    return read(Settings, found, str(path))


def __getattr__(name: str):
    """Read the file when a program first asks for SETTINGS.

    A mistake in it still stops the program there. But `report_failure.py` has to get past it, to
    tell the owner.
    """
    if name != "SETTINGS":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = load()
    return globals()[name]


def owner() -> str | None:
    """The person who decides, also when another line of the file has a mistake."""
    try:
        return load().owner
    except FactoryError:
        path = FOLDER / "settings.toml"
        text = path.read_text(errors="replace") if path.is_file() else ""
        line = re.search(r"""^owner\s*=\s*["']([\w-]+)["']""", text, re.MULTILINE)
        return line[1] if line else code_owner()


def code_owner() -> str | None:
    """The person who owns every file, for when the settings name nobody."""
    path = Path(".github/CODEOWNERS")
    text = path.read_text(errors="replace") if path.is_file() else ""
    line = re.search(r"^\*\s+@([\w-]+)\s*$", text, re.MULTILINE)
    return line and line[1]
