"""Run an agent as a Claude Managed Agent.

Anthropic runs the model and gives each session a container of its own. Neither the model nor the
code in that container is given a GitHub token. Anthropic keeps the tokens outside and adds them to
what leaves: one to what Git sends, one to the calls of GitHub's tools. It does the same with the
keys that the worker's tests may use, and the container has only a stand-in for each.

agents/worker/claude.py and agents/reviewer/claude.py have what differs between the two agents.

Another platform needs a module like this one, with a class that fits `Platform` in common.py. It
goes into PLATFORMS in agent_task.py, and then a repository can choose it for each agent.
"""

from __future__ import annotations

import base64
import math
import os
import struct
import time
from pathlib import Path

from light_factory.agents.network import REGISTRIES, hosts_for
from light_factory.agents.reviewer import claude as reviewer
from light_factory.agents.worker import claude as worker
from light_factory.agents.worker.mcps import MCP_KEYS, MCPS
from light_factory.helpers import screenshots
from light_factory.helpers.bots import Bot, identity
from light_factory.helpers.screenshots import File
from light_factory.platforms.common import DONE, addition, instructions, lookups, mcp_credential
from shared import github
from shared.settings import SETTINGS, FactoryError

AGENTS = {"worker": worker, "reviewer": reviewer}
MAX_MINUTES = 50  # for one message to an agent, because its GitHub tokens last an hour
# What the model takes as a picture: pixels on each side, and bytes before they are written as text.
MAX_PIXELS, MAX_PICTURE = 8000, 3_500_000
OUTPUTS = "/mnt/session/outputs"  # Anthropic hands over the files in this folder
GITHUB = {"type": "url", "name": "github", "url": "https://api.githubcopilot.com/mcp/"}


def toolset(kind: str, policies: dict[str, str], **which: str) -> dict:
    """Only these tools of a set, each with its policy."""
    return {
        "type": kind,
        **which,
        "default_config": {"enabled": False},
        "configs": [
            {"name": name, "enabled": True, "permission_policy": {"type": policy}}
            for name, policy in policies.items()
        ],
    }


def function(name: str, description: str, fields: dict[str, str]) -> dict:
    """A tool that this program runs, with a type for each field."""
    return {
        "type": "custom",
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": {field: {"type": kind} for field, kind in fields.items()},
            "required": [*fields],
        },
    }


def definition(kind: str, repo: str, model: str) -> dict:
    """An agent as Anthropic stores it, and as its console shows it."""
    agent, mcps = AGENTS[kind], SETTINGS.agents.worker_mcps if kind == "worker" else []
    servers = {GITHUB["name"]: (GITHUB["url"], *agent.GITHUB_TOOLS)}
    servers |= {mcp: MCPS[mcp] for mcp in mcps}
    prompt = instructions(kind, repo, OUTPUTS)
    if kind == "worker":
        prompt += addition(kind, "claude")
        if "context7" in mcps:
            prompt += addition(kind, "context7")
    return {
        "name": agent.NAME,
        "model": {"id": model, "effort": agent.EFFORT},
        "system": prompt,
        "mcp_servers": [{"type": "url", "name": n, "url": url} for n, (url, *_) in servers.items()],
        "tools": [
            toolset("agent_toolset_20260401", agent.TOOLS),
            *(
                toolset("mcp_toolset", dict.fromkeys(tools, "auto"), mcp_server_name=name)
                for name, (_, *tools) in servers.items()
            ),
            *(function(name, *what) for name, what in agent.OWN_TOOLS.items()),
        ],
        "multiagent": agent.SUBAGENTS,
    }


def environment(kind: str) -> dict:
    """The container, and what it can reach. With keys, the worker gets one of its own."""
    alone = kind == "worker" and SETTINGS.agents.worker_keys
    return {
        "name": "software-factory-worker" if alone else "software-factory",
        "config": {
            "type": "cloud",
            "networking": {
                "type": "limited",  # to these hosts, the repository and GitHub's tools
                "allow_mcp_servers": True,
                "allowed_hosts": [*REGISTRIES, *hosts_for(kind)],
            },
        },
    }


def hidden(name: str, key: str) -> dict:
    """A key that the container never sees, only a stand-in in the variable with this name."""
    return {
        "type": "environment_variable",
        "secret_name": name,
        "secret_value": key,
        "networking": {"type": "limited", "allowed_hosts": SETTINGS.agents.worker_keys[name]},
        "injection_location": {"header": True, "body": False},
    }


def sign_in():
    """Prove to Anthropic which GitHub workflow this is, so no API key is stored anywhere."""
    from anthropic import Anthropic
    from anthropic.lib.credentials import WorkloadIdentityCredentials

    credentials = WorkloadIdentityCredentials(
        # Called again when the access token runs out
        identity_token_provider=lambda: identity("https://api.anthropic.com"),
        federation_rule_id=os.environ["ANTHROPIC_FEDERATION_RULE_ID"],
        organization_id=os.environ["ANTHROPIC_ORGANIZATION_ID"],
        service_account_id=os.environ["ANTHROPIC_SERVICE_ACCOUNT_ID"],
        workspace_id=os.environ["ANTHROPIC_WORKSPACE_ID"],
    )
    return Anthropic(credentials=credentials, max_retries=8)


def sync(resource, definition: dict):
    """Make Anthropic's copy match this file. The first run creates it."""
    for item in resource.list():
        if item.name == definition["name"]:
            return resource.update(item.id, **definition)
    return resource.create(**definition)


def message(text: str) -> dict:
    return {"type": "user.message", "content": [{"type": "text", "text": text}]}


def budget(cents: int) -> dict:
    return {"type": "limit", "max_list_cost": {"amount": str(cents), "currency": "USD"}}


class Agent:
    """The worker or a reviewer, at work in its container."""

    ROLES = ("worker", "reviewer")
    MODELS = ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5")
    NEEDS = (
        "ANTHROPIC_FEDERATION_RULE_ID",
        "ANTHROPIC_ORGANIZATION_ID",
        "ANTHROPIC_SERVICE_ACCOUNT_ID",
        "ANTHROPIC_WORKSPACE_ID",
    )
    HIDES_KEYS = True  # from the container, which gets a stand-in for each
    MCPS = MCP_KEYS

    def __init__(
        self,
        kind: str,
        bot: Bot,
        commit: str,
        title: str,
        text: str,
        cents: int,
        model: str,
        keys: dict[str, str] | None = None,
    ):
        self.kind, self.bot, self.last_stop = kind, bot, None
        self.client = sign_in()
        self.vault = self.client.beta.vaults.create(display_name=title[:200]).id
        try:
            self.start(commit, title, text, cents, model, keys or {})
        except BaseException:
            self.close()  # nobody else knows this vault, and a key in it would stay valid
            raise

    def start(
        self, commit: str, title: str, text: str, cents: int, model: str, keys: dict[str, str]
    ) -> None:
        client, kind, bot = self.client, self.kind, self.bot
        for_git, for_tools = self.new_tokens()
        access = {"type": "static_bearer", "mcp_server_url": GITHUB["url"]}
        self.credential = client.beta.vaults.credentials.create(
            vault_id=self.vault, auth={**access, "token": for_tools}
        ).id
        for name, key in keys.items():
            auth = mcp_credential(name, key) or hidden(name, key)
            client.beta.vaults.credentials.create(vault_id=self.vault, auth=auth)
        repository = {
            "type": "github_repository",
            "url": f"https://github.com/{bot.repo}",
            "checkout": {"type": "commit", "sha": commit},
            "authorization_token": for_git,
        }
        self.id = client.beta.sessions.create(
            agent=sync(client.beta.agents, definition(kind, bot.repo, model)).id,
            environment_id=sync(client.beta.environments, environment(kind)).id,
            title=title,
            resources=[repository],
            vault_ids=[self.vault],
            budget=budget(cents),
            initial_events=[message(text)],
        ).id
        workspace = f"workspaces/{os.environ['ANTHROPIC_WORKSPACE_ID']}"
        self.link = f"https://platform.claude.com/{workspace}/agents/sessions/{self.id}"
        github.report(f"The {kind} is at work: {self.link}")

    def new_tokens(self) -> tuple[str, str]:
        """One for Git and one for GitHub's tools."""
        if self.kind == "worker":
            # In a private repository, only a token that can read the branch may open the pull
            # request. Without that, GitHub says "not all refs are readable".
            for_tools = self.bot.token(pull_requests="write", contents="read")
            return self.bot.token(contents="write"), for_tools
        # With Git, the reviewer can only read. Its other token has every permission of its App,
        # because GitHub counts an approval only from a bot that is allowed to write.
        return self.bot.token(contents="read"), self.bot.token()

    def wake(self, text: str, cents: int) -> str:
        """Continue the worker's session. Its old tokens may have run out, so it gets new ones."""
        sessions, credentials = self.client.beta.sessions, self.client.beta.vaults.credentials
        for_git, for_tools = self.new_tokens()
        (repository,) = sessions.resources.list(self.id)
        sessions.resources.update(repository.id, session_id=self.id, authorization_token=for_git)
        access = {"type": "static_bearer", "token": for_tools}
        credentials.update(self.credential, vault_id=self.vault, auth=access)
        sessions.update(self.id, budget=budget(cents))
        sessions.events.send(self.id, events=[message(text)])
        return self.finish()

    def finish(self) -> str:
        """Wait until the agent stops, and return DONE or why it stopped early."""
        stopped = self.wait()
        github.report(f"The {self.kind} stopped: {stopped}. Cost: ${self.cents() / 100:.2f}")
        if self.kind == "worker" and SETTINGS.agents.worker_mcps:
            github.report(self.lookups())
        return stopped

    def lookups(self) -> str:
        """What the log says about `worker_mcps`. The calls of its copies are not in here."""
        kinds = ["agent.mcp_tool_use", "agent.mcp_tool_result"]
        events = list(self.client.beta.sessions.events.list(self.id, types=kinds))
        asked = {
            event.id: event.mcp_server_name
            for event in events
            if event.type == kinds[0] and event.mcp_server_name in SETTINGS.agents.worker_mcps
        }
        failed = [
            asked[event.mcp_tool_use_id]
            for event in events
            if event.type == kinds[1] and event.is_error and event.mcp_tool_use_id in asked
        ]
        return lookups([*asked.values()], failed)

    def wait(self) -> str:
        events = self.client.beta.sessions.events
        # The session can be idle for a moment before a copy's report wakes the worker again.
        states = ["session.status_running", "session.status_idle", "session.status_terminated"]
        deadline = time.monotonic() + MAX_MINUTES * 60
        while time.monotonic() < deadline:
            time.sleep(20)
            last = next(iter(events.list(self.id, types=states, order="desc", limit=1)), None)
            if last is None or last.id == self.last_stop or last.type == states[0]:
                continue
            self.last_stop = last.id
            if last.type == "session.status_terminated":
                return f"terminated{self.trouble()}"
            if last.stop_reason.type == "end_turn":
                return DONE
            if last.stop_reason.type == "retries_exhausted":
                return f"retries_exhausted{self.trouble()}"
            if last.stop_reason.type != "requires_action":
                return last.stop_reason.type
            waiting = last.stop_reason.event_ids
            calls = events.list(self.id, types=["agent.custom_tool_use"], order="desc")
            ours = {call.id: call for call in calls if call.id in waiting}
            # The agent asks before a call that Anthropic could not judge. Nobody can say yes here.
            no = {"type": "user.tool_confirmation", "result": "deny"}
            no["deny_message"] = (
                "Nobody can approve this. Find another way, or say what is missing."
            )
            answers = [
                self.show(ours[call]) if call in ours else {**no, "tool_use_id": call}
                for call in waiting
            ]
            events.send(self.id, events=answers)
        events.send(self.id, events=[{"type": "user.interrupt"}])
        return "time ran out"

    def show(self, call) -> dict:
        """Give the worker one of its own screenshots to look at."""
        answer = {"type": "user.custom_tool_result", "custom_tool_use_id": call.id}
        try:
            data = base64.b64encode(self.picture(str(call.input.get("name")))).decode()
            picture = {"type": "base64", "media_type": "image/png", "data": data}
            return {**answer, "content": [{"type": "image", "source": picture}]}
        except FactoryError as error:
            text = [{"type": "text", "text": str(error)}]
            return {**answer, "content": text, "is_error": True}

    def picture(self, name: str) -> bytes:
        """The newest screenshot with this name, if the model can look at it."""
        found = {Path(file.filename).name: file for file in self.saved()}.get(name)
        if not found:
            raise FactoryError(
                f"There is no {name!r} in {OUTPUTS}/{screenshots.FOLDER}. Give only the name of a file there"
            )
        if found.size_bytes > MAX_PICTURE:
            raise FactoryError(f"It is larger than {MAX_PICTURE:,} bytes. Cut it to what matters")
        data = self.client.beta.files.download(found.id).read()
        if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
            raise FactoryError("Only a PNG can be shown")
        if max(struct.unpack(">II", data[16:24])) > MAX_PIXELS:
            raise FactoryError(
                f"It has more than {MAX_PIXELS} pixels on a side. Cut it to what matters"
            )
        return data

    def trouble(self) -> str:
        """The kind of Anthropic's last error. A `billing_error` means that a spending limit is used up."""
        events = self.client.beta.sessions.events
        last = events.list(self.id, types=["session.error"], order="desc", limit=1)
        return "".join(f" ({event.error.type})" for event in last.data)

    def cents(self) -> int:
        cost = self.client.beta.sessions.retrieve(self.id).usage.list_cost
        return math.ceil(float(cost.amount)) if cost else 0

    def saved(self) -> list:
        """What the worker saved, the newest of each name. Anthropic lists it a moment after it stops."""
        files = self.client.beta.files

        def listed():
            # Only this version of the API knows `scope_id`.
            found = files.list(scope_id=self.id, betas=["managed-agents-2026-04-01"])
            # It also lists what a session starts with. The newest of each name counts.
            mine = sorted((f for f in found if f.downloadable), key=lambda f: f.created_at)
            return list({Path(f.filename).name: f for f in mine}.values()) or None

        return github.wait_for(listed, minutes=0.25, every=5) or []

    def files(self) -> list[File]:
        """The screenshots that the worker saved."""
        files = self.client.beta.files
        return [
            File(Path(f.filename).name, f.size_bytes, lambda f=f: files.download(f.id).read())
            for f in self.saved()
        ]

    def last_message(self) -> str:
        events = self.client.beta.sessions.events
        said = events.list(self.id, types=["agent.message"], order="desc", limit=1)
        last = next(iter(said), None)
        return " ".join(part.text for part in last.content) if last else ""

    def last_words(self) -> str:
        """The start of the agent's last message, for when it did not do its part."""
        return " ".join(self.last_message().split())[:500] or "it said nothing"

    def close(self) -> None:
        """Delete Anthropic's copy of the token for GitHub's tools, and of the keys."""
        self.client.beta.vaults.delete(self.vault)
