"""What every platform needs: the class that it has to have, an agent's instructions, and its keys."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from light_factory.agents.network import hosts_for
from light_factory.agents.worker.mcps import MCP_KEYS, MCPS
from light_factory.helpers import read_keys, screenshots
from light_factory.helpers.bots import Bot
from light_factory.helpers.screenshots import File
from shared.settings import FOLDER, SETTINGS, FactoryError

AGENTS = Path(__file__).parents[1] / "agents"
DONE = "done"  # what a platform says when an agent did its part and stopped


def instructions(kind: str, repo: str, published: str = "") -> str:
    """The prompt for the worker or the reviewer, with what the repository adds to it.

    `published` is the folder in the container whose files the platform hands over.

    That is a file with the same name beside its settings. The worker's says how to prepare the
    container and how to run the tests, and the reviewer's says what else those tests cover.
    """
    hosts = ["npm", "PyPI", *hosts_for(kind)]
    parts = {
        "{{name}}": repo.split("/")[1],  # its folder in the container has this name
        "{{hosts}}": f"{', '.join(hosts[:-1])} and {hosts[-1]}",
        "{{screenshots}}": f"{published}/{screenshots.FOLDER}",
        "{{added}}": (FOLDER / f"{kind}.md").read_text().strip(),
    }
    text = (AGENTS / kind / "prompt.md").read_text()
    for place, part in parts.items():
        text = text.replace(place, part)
    if kind == "worker" and (keys := SETTINGS.agents.worker_keys):
        names = " and ".join(f"`{name}`" for name in keys)
        text += addition("worker", "keys").replace("{{keys}}", names)
    return text


def addition(kind: str, name: str) -> str:
    """A part of an agent's prompt that it only gets on one platform, or with one setting."""
    return f"\n{(AGENTS / kind / f'prompt_{name}.md').read_text()}"


def mcp_credential(name: str, key: str) -> dict | None:
    """The credential for one of `worker_mcps`, or None if the key with this name is for the tests."""
    for mcp in SETTINGS.agents.worker_mcps:
        if MCP_KEYS[mcp] == name:
            return {"type": "static_bearer", "mcp_server_url": MCPS[mcp][0], "token": key}
    return None


def lookups(used: list[str], failed: list[str]) -> str:
    """How often the worker has used `worker_mcps` in its session, for judging their worth.

    Only counts, because the log can be public.
    """
    counts = [
        f"{name} {used.count(name)} times, {failed.count(name)} of them without an answer"
        for name in SETTINGS.agents.worker_mcps
    ]
    return f"So far the worker used {'; '.join(counts)}."


def worker_keys(token: str, for_mcps: Iterable[str] = ()) -> dict[str, str]:
    """The keys that the worker's tests and MCP servers need, by name. Only 1Password stores them."""
    wanted = [*SETTINGS.agents.worker_keys, *for_mcps]
    if not wanted:
        return {}
    for name, hosts in SETTINGS.agents.worker_keys.items():
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            raise FactoryError(f"worker_keys has {name!r}, which is no name for a variable")
        # Without a host a key is of no use, and with a pattern it could go to a stranger's.
        if not hosts or not all(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", h) for h in hosts):
            raise FactoryError(f"worker_keys needs the exact hosts for {name}")
    if not token:
        raise FactoryError(
            f"{', '.join(wanted)} needs the secret OP_SERVICE_ACCOUNT_TOKEN. Save it in the GitHub environment "
            "`factory`, and pass it on in factory-agent-task.yml"
        )
    script = read_keys.__file__
    # Nothing but what uv needs, so it cannot act as this workflow.
    env = {n: os.environ[n] for n in ("PATH", "HOME", "SSL_CERT_FILE") if n in os.environ}
    command = ["uv", "run", "--quiet", "--no-config", "--locked", "--script", script, *wanted]
    try:
        done = subprocess.run(
            command,
            env={**env, "OP_SERVICE_ACCOUNT_TOKEN": token},
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise FactoryError(f"could not read worker_keys: {type(error).__name__}") from None
    if done.returncode:
        said = (done.stderr.strip().splitlines() or ["no reason"])[-1]
        raise FactoryError(f"could not read worker_keys: {said}")
    # Only a line of names, because anything else there could quote what the program read.
    for line in done.stderr.splitlines():
        fix = re.escape(read_keys.UNUSED_FIX)
        if re.fullmatch(rf"{re.escape(read_keys.UNUSED)}[A-Z0-9_, ]+{fix}", line):
            print(f"::warning::{line}", flush=True)
    keys = json.loads(done.stdout)
    for name, key in keys.items():
        if not re.fullmatch(r"[!-~]+", key):  # what a header can hold, and a log can mask
            raise FactoryError(f"the key {name} is empty, or has a space or more than one line")
        print(f"::add-mask::{key}", flush=True)
    return keys


class Platform(Protocol):
    """What a platform's class needs. An object of it is one agent, which starts at once.

    Everything that the agent does on GitHub has to come from the bot that it gets here. A platform
    that acts there as a person cannot take part, because the rules for `main` count on the bots.
    """

    ROLES: tuple[str, ...]  # "worker", "reviewer" or both
    MODELS: tuple[str, ...]  # that a repository can choose from; the first is the default
    NEEDS: tuple[str, ...]  # the variables and secrets that it cannot work without
    link: str  # to what the agent did, for the owner. Only a worker needs it
    HIDES_KEYS: bool  # whether the worker's container gets a stand-in for each of `worker_keys`
    MCPS: dict[str, str]  # the `worker_mcps` that a worker can have here, and the key for each

    def __init__(
        self, kind: str, bot: Bot, commit: str, title: str, text: str, cents: int, model: str
    ):
        """Start on this commit of `main`. The platform itself stops the agent at `cents`."""

    def finish(self) -> str:
        """Wait until the agent stops, and return DONE or why it stopped early."""

    def wake(self, text: str, cents: int) -> str:
        """Send the agent a message, and wait again. Only a worker needs this."""

    def cents(self) -> int:
        """What it cost so far, or its limit when the platform cannot say."""

    def files(self) -> list[File]:
        """The screenshots that the agent saved. Only a worker needs this."""

    def last_message(self) -> str: ...

    def last_words(self) -> str:
        """The start of its last message, on one line."""

    def close(self) -> None:
        """Delete what the platform should not keep, such as tokens."""
