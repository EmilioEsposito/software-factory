"""Run a reviewer on Codex, in a session of OpenAI's Agents API.

OpenAI runs the model and gives each session a container of its own. The container gets the
repository as a file and cannot reach GitHub, so there is no token in it. OpenAI keeps the token for
GitHub's tools outside, and calls those tools itself.

It cannot run the worker yet. A worker has to push for longer than the hour that its token lasts, and
a running container never gets a new one.
"""

from __future__ import annotations

import contextlib
import math
import os
import tempfile
import time
from pathlib import Path

import github
from agents import DONE, Bot, identity, instructions
from settings import SETTINGS, FactoryError

MAX_MINUTES = 50  # because its GitHub token lasts an hour
GITHUB_TOOLS = "https://api.githubcopilot.com/mcp/"
COPY = "/workspace/repository.git"  # where the container has what we send
# How far back the history goes that a reviewer gets. OpenAI takes at most 50 MiB for a container,
# all files together, and a whole history can be larger.
DEPTH = 500

TOOLS = [
    {
        "type": "mcp",
        "server_label": "github",
        "transport": {"type": "http", "server_url": GITHUB_TOOLS},
        "connection_origin": "service",  # from OpenAI, not from the container
        "allowed_tools": ["pull_request_review_write", "add_comment_to_pending_review"],
        "required": True,  # without these it could not submit its review
    },
    {"type": "web_search", "mode": "disabled"},
]


def sign_in():
    """Prove to OpenAI which GitHub workflow this is, so no API key is stored anywhere."""
    from openai import OpenAI

    who = {"token_type": "jwt", "get_token": lambda: identity("https://api.openai.com/v1")}
    return OpenAI(
        workload_identity={
            "identity_provider_id": os.environ["OPENAI_IDENTITY_PROVIDER_ID"],
            "service_account_id": os.environ["OPENAI_SERVICE_ACCOUNT_ID"],
            "provider": who,
        },
        max_retries=8,
    )


def pack(folder: str) -> Path:
    """Put `main` and the worker's branches, with their newest history, into one file.

    A clone of what is in it has that as `origin`, so the reviewer can fetch a branch as from GitHub.
    It is no Git bundle, because Git cannot clone one that lacks a part of the history.
    """
    name, depth = Path(COPY).name, f"--depth={DEPTH}"
    copy, file = f"{folder}/{name}", Path(folder, "repository.tar")
    origin = github.run("git", "remote", "get-url", "origin")
    github.run("git", "clone", "--bare", "--single-branch", "--branch", "main", depth, origin, copy)
    branches = "refs/heads/factory-agent/*:refs/heads/factory-agent/*"
    github.run("git", "-C", copy, "fetch", depth, "origin", branches)
    # The address of the origin stays here, in case it has a token.
    github.run("git", "-C", copy, "remote", "remove", "origin")
    github.run("tar", "-cf", str(file), "-C", folder, name)
    return file


def environment(repo: str, commit: str, file: str) -> dict:
    """The container: what is in it, and the hosts that it can reach."""
    folder = f"/workspace/{repo.split('/')[1]}"
    return {
        "type": "openai_hosted",
        "network": {
            "access": "restricted",
            "allowed_domains": [
                "registry.npmjs.org",
                "pypi.org",
                "files.pythonhosted.org",
                *SETTINGS.agents.allowed_hosts,
            ],
        },
        "files": [{"type": "file_id", "file_id": file, "path": f"{COPY}.tar"}],
        "setup_commands": [
            {"command": f"tar -xf {COPY}.tar --no-same-owner -C /workspace"},
            {"command": f"git clone --quiet {COPY} {folder}"},
            {"command": f"git -C {folder} checkout --quiet --detach {commit}"},
        ],
    }


class Agent:
    """A reviewer, at work in its container."""

    ROLES = ("reviewer",)
    # What a million tokens cost in cents: new input with its place in the cache, input from the
    # cache, and output. https://developers.openai.com/api/docs/pricing
    PRICES = {"gpt-6.3-astra": (1000, 40, 4000), "gpt-6.2-sol": (250, 10, 1000)}
    MODELS = tuple(PRICES)
    NEEDS = ("OPENAI_IDENTITY_PROVIDER_ID", "OPENAI_SERVICE_ACCOUNT_ID")
    HIDES_KEYS = False

    def __init__(
        self, kind: str, bot: Bot, commit: str, title: str, text: str, cents: int, model: str
    ):
        self.kind, self.limit, self.model = kind, cents, model
        self.id = self.vault = self.file = None
        self.client = sign_in()
        try:
            self.start(bot, commit, title, text)
        except BaseException:
            self.close()  # nobody else knows about what is there already
            raise
        github.report(f"The {kind} is at work on Codex, in session `{self.id}`")

    def start(self, bot: Bot, commit: str, title: str, text: str) -> None:
        agents = self.client.beta.agents
        with tempfile.TemporaryDirectory() as folder:
            self.file = self.client.files.create(
                file=pack(folder),
                purpose="user_data",
                expires_after={"anchor": "created_at", "seconds": 24 * 60 * 60},
            ).id
        self.vault = agents.vaults.create(name=title[:60]).id
        # With every permission of its App, because GitHub counts an approval only from a bot that
        # is allowed to write.
        access = {"type": "static_bearer", "mcp_server_url": GITHUB_TOOLS, "token": bot.token()}
        agents.vaults.credentials.create(self.vault, name="github", auth=access)
        session = agents.sessions.create(
            agent={
                "model": self.model,
                "reasoning": {"effort": "medium"},
                "instructions": instructions(self.kind, bot.repo),
                "tools": TOOLS,
                "multi_agent": {"enabled": False},
            },
            environment=environment(bot.repo, commit, self.file),
            input=text,
            review="auto_review",  # OpenAI checks what needs an approval, and can refuse it
            spend_control={"limit": self.limit},
            vault_ids=[self.vault],
        )
        self.id = session.id
        if session.spend_control.limit != self.limit:
            raise FactoryError("OpenAI did not accept the limit on what this agent may cost")

    def finish(self) -> str:
        """Wait until the agent stops, and return DONE or why it stopped early."""
        stopped = self.wait()
        github.report(f"The {self.kind} stopped: {stopped}. Cost: ${self.cents() / 100:.2f}")
        return stopped

    def wait(self) -> str:
        agents = self.client.beta.agents
        deadline = time.monotonic() + MAX_MINUTES * 60
        while time.monotonic() < deadline:
            time.sleep(20)
            session = agents.sessions.retrieve(self.id)
            if session.status in ("failed", "budget_reached"):
                return session.error or session.status
            # "idle" can also mean that the container is not ready, so only a turn shows the end.
            turn = next(iter(agents.sessions.turns.list(self.id, order="desc", limit=1)), None)
            if turn is None:
                if agents.environments.retrieve(session.environment.id).status == "failed":
                    return "its container did not start"
            elif turn.status == "completed":
                return DONE
            elif turn.status in ("failed", "cancelled"):
                return turn.error.code if turn.error else turn.status
            # Nobody can approve a call here.
            no = {"type": "agent.session.input.mcp_approval_request_result"}
            no["response"] = {"type": "mcp_tool_call", "decision": "deny"}
            asked = [a for a in session.required_actions if a.type == "mcp_approval_request"]
            if asked:
                answers = [{**no, "request_id": action.request_id} for action in asked]
                agents.sessions.events.create(self.id, events=answers)
        agents.sessions.events.create(self.id, events=[{"type": "agent.session.input.cancel"}])
        return "time ran out"

    def cents(self) -> int:
        """What it cost. OpenAI can leave that out for minutes, but its tokens show it too.

        Without both, count all that it was allowed to cost, so the task stays below its limit.
        """

        def known():
            session = self.client.beta.agents.sessions.retrieve(self.id)
            if session.spend_control.consumed is not None:
                return session.spend_control.consumed + 1  # OpenAI leaves out a part of a cent
            if not (used := session.usage) or not used.total_tokens:
                return None
            cached = used.input_tokens_details.cached_tokens
            tokens = (used.input_tokens - cached, cached, used.output_tokens)
            prices = self.PRICES[self.model]
            return math.ceil(sum(n * p for n, p in zip(tokens, prices, strict=True)) / 1e6)

        if (spent := github.wait_for(known, minutes=2)) is not None:
            return spent
        github.report(
            f"OpenAI does not say what the {self.kind} cost, so it counts as all that it was allowed "
            f"to cost: ${self.limit / 100:.2f}"
        )
        return self.limit

    def last_message(self) -> str:
        for item in self.client.beta.agents.sessions.items.list(self.id, order="desc"):
            if item.type == "message" and item.role == "assistant":
                return item.output_text
        return ""

    def last_words(self) -> str:
        """The start of the agent's last message, for when it did not do its part."""
        return " ".join(self.last_message().split())[:500] or "it said nothing"

    def close(self) -> None:
        """Delete the token, the copy of the repository, and the session.

        OpenAI keeps the container of a session alive, and it costs money for as long as it runs.
        """
        agents = self.client.beta.agents
        for delete, what in (
            (agents.vaults.delete, self.vault),
            (agents.sessions.delete, self.id),
            (self.client.files.delete, self.file),
        ):
            if what:
                with contextlib.suppress(Exception):  # so that the others are still deleted
                    delete(what)
