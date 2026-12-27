"""Run an agent on Codex, in a session of OpenAI's Agents API.

OpenAI runs the model and gives each session a container of its own. The container gets the
repository as a file and cannot reach GitHub, so there is no token in it.

A reviewer has GitHub's tools. OpenAI keeps the token for them outside, and calls those tools itself.

A worker gets no token at all, because one lasts an hour and a running container never gets a new
one. Its `origin` is a copy inside the container. When it stops, OpenAI publishes what it pushed there
as a file, and this program pushes that to GitHub as the worker's bot. Its two tools are functions of
this program.
"""

from __future__ import annotations

import base64
import contextlib
import math
import os
import shlex
import tempfile
import time
from pathlib import Path

import github
import screenshots
from agents import (
    DOCS,
    DONE,
    MCP_KEYS,
    MCPS,
    Bot,
    hosts_for,
    identity,
    instructions,
    lookups,
    mcp_credential,
)
from screenshots import File
from settings import FOLDER, SETTINGS, FactoryError

MAX_MINUTES = 50  # for one message, because the token for GitHub's tools lasts an hour
GITHUB_TOOLS = "https://api.githubcopilot.com/mcp/"
COPY = "/workspace/repository.git"  # where the container has what we send
# How far back the history goes that an agent gets. OpenAI takes at most 50 MiB for a container,
# all files together, and a whole history can be larger.
DEPTH = 500
BRANCHES = "refs/heads/factory-agent/*"
OUTPUT = "/workspace/outputs/branches.bundle"  # OpenAI publishes this folder after each turn
MAX_OUTPUT = 50 * 2**20
# The repository's script that installs its tools and starts its database. Only before the worker
# starts may a command change the system. If the script fails, the worker still starts, reads why in
# this log and does what it can.
PREPARE = f"{FOLDER}/container.sh"
PREPARED = "/tmp/container.log"

# What the worker's `origin` does with a push. GitHub has the same rules, and the program checks what
# comes out, so these are only here to tell the worker at once.
HOOKS = {
    "update": """#!/bin/sh
case "$1" in refs/heads/factory-agent/*) exit 0 ;; esac
echo "You can only push to a branch that starts with factory-agent/" >&2
exit 1
""",
    "post-receive": f"""#!/bin/sh
mkdir -p {Path(OUTPUT).parent}
git bundle create --quiet {OUTPUT}.new --branches='factory-agent/*' --not main &&
  mv {OUTPUT}.new {OUTPUT}
""",
}


def server(name: str, url: str, *tools: str, required: bool) -> dict:
    """An MCP server with the only tools of it that the agent may use."""
    return {
        "type": "mcp",
        "server_label": name,
        "transport": {"type": "http", "server_url": url},
        "connection_origin": "service",  # from OpenAI, not from the container
        "allowed_tools": [*tools],
        "required": required,
    }


def function(name: str, description: str, **fields: str) -> dict:
    """A tool that this program runs, with a type for each field."""
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {field: {"type": kind} for field, kind in fields.items()},
            "required": [*fields],
            "additionalProperties": False,
        },
    }


WORKER_TOOLS = [
    function(
        "create_pull_request",
        "Open a draft pull request to `main` from a branch that you pushed.",
        **{"branch": "string", "title": "string", "body": "string"},
    ),
    function(
        "add_reply_to_pull_request_comment",
        "Reply to a comment on a line of a pull request.",
        **{"pull_request": "integer", "comment": "integer", "body": "string"},
    ),
    {"type": "web_search", "mode": "disabled"},
]
REVIEWER_TOOLS = [
    server(
        "github",
        GITHUB_TOOLS,
        "pull_request_review_write",
        "add_comment_to_pending_review",
        required=True,  # without these it could not submit its review
    ),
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


def pack(folder: str) -> tuple[Path, Path]:
    """Put `main` and the worker's branches, with their newest history, into a copy and a file of it.

    A clone of what is in it has that as `origin`, so an agent can fetch a branch as from GitHub.
    It is no Git bundle, because Git cannot clone one that lacks a part of the history.
    """
    name, depth = Path(COPY).name, f"--depth={DEPTH}"
    copy, file = Path(folder, name), Path(folder, "repository.tar")
    origin = github.run("git", "remote", "get-url", "origin")
    main = ("--single-branch", "--branch", "main")
    github.run("git", "clone", "--bare", *main, depth, origin, str(copy))
    # With `main` again, because Git fails if there is nothing to fetch, as before the first task.
    refs = ("refs/heads/main:refs/heads/main", f"{BRANCHES}:{BRANCHES}")
    github.run("git", "-C", str(copy), "fetch", depth, "origin", *refs)
    # The address of the origin stays here, in case it has a token.
    github.run("git", "-C", str(copy), "remote", "remove", "origin")
    github.run("tar", "-cf", str(file), "-C", folder, name)
    return copy, file


def environment(kind: str, repo: str, commit: str, file: str) -> dict:
    """The container: what is in it, and the hosts that it can reach."""
    folder = f"/workspace/{repo.split('/')[1]}"
    commands = [
        f"tar -xf {COPY}.tar --no-same-owner -C /workspace",
        f"git clone --quiet {COPY} {folder}",
        f"git -C {folder} checkout --quiet --detach {commit}",
    ]
    if kind == "worker":
        commands += [
            f"mkdir -p {Path(OUTPUT).parent} {COPY}/hooks",
            f"git -C {COPY} config receive.denyNonFastForwards true",
            f"git -C {COPY} config receive.denyDeletes true",
        ]
        for name, text in HOOKS.items():
            hook = f"{COPY}/hooks/{name}"
            commands.append(f"printf %s {shlex.quote(text)} > {hook} && chmod +x {hook}")
        # Last, and never with an exit status, because OpenAI would not start the worker then.
        run = f"timeout 600 bash {PREPARE} > {PREPARED} 2>&1"
        commands.append(f"cd {folder} && if [ -f {PREPARE} ]; then {run} || true; fi")
    return {
        "type": "openai_hosted",
        "network": {
            "access": "restricted",
            "allowed_domains": [
                "registry.npmjs.org",
                "pypi.org",
                "files.pythonhosted.org",
                *hosts_for(kind),
            ],
        },
        "files": [{"type": "file_id", "file_id": file, "path": f"{COPY}.tar"}],
        "setup_commands": [{"command": command} for command in commands],
    }


def hidden(name: str, key: str) -> dict:
    """A key that the container never sees, only a stand-in in the variable with this name."""
    return {
        "type": "environment_variable",
        "secret_name": name,
        "secret_value": key,
        "networking": {"type": "limited", "allowed_hosts": SETTINGS.agents.worker_keys[name]},
    }


class Agent:
    """The worker or a reviewer, at work in its container."""

    ROLES = ("worker", "reviewer")
    # What a million tokens cost in cents: new input with its place in the cache, input from the
    # cache, and output. https://developers.openai.com/api/docs/pricing
    PRICES = {
        "gpt-6.3-astra": (1000, 40, 4000),
        "gpt-6.2-sol": (250, 10, 1000),
        "gpt-6-luna": (12.5, 1, 50),
    }
    MODELS = tuple(PRICES)
    NEEDS = ("OPENAI_IDENTITY_PROVIDER_ID", "OPENAI_SERVICE_ACCOUNT_ID")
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
        self.kind, self.bot, self.limit, self.model = kind, bot, cents, model
        self.id = self.vault = self.file = self.last_turn = None
        self.answered, self.to_open = set(), None
        self.said = None  # its last message, if we had to ask for its commits after that
        self.updates = 0  # how often the container got what is new on GitHub
        # The session is gone at the end, so all that the owner can look at is the run.
        run = f"{bot.repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        self.link = f"{os.environ['GITHUB_SERVER_URL']}/{run}"
        self.temporary = tempfile.TemporaryDirectory()
        self.client = sign_in()
        try:
            self.start(commit, title, text, keys or {})
        except BaseException:
            self.close()  # nobody else knows about what is there already
            raise
        github.report(f"The {kind} is at work on Codex, in session `{self.id}`")

    def start(self, commit: str, title: str, text: str, keys: dict[str, str]) -> None:
        agents, kind, bot = self.client.beta.agents, self.kind, self.bot
        self.copy, file = pack(self.temporary.name)
        self.file = self.client.files.create(
            file=file,
            purpose="user_data",
            expires_after={"anchor": "created_at", "seconds": 24 * 60 * 60},
        ).id
        self.vault = agents.vaults.create(name=title[:60]).id
        prompt = instructions(kind, bot.repo, str(Path(OUTPUT).parent))
        tools = REVIEWER_TOOLS
        if kind == "worker":
            prompt += (
                "\n" + Path(__file__).with_name("prompts").joinpath("worker-codex.md").read_text()
            )
            mcps = SETTINGS.agents.worker_mcps
            prompt += DOCS if "context7" in mcps else ""
            tools = [*WORKER_TOOLS, *(server(mcp, *MCPS[mcp], required=False) for mcp in mcps)]
            secrets = {
                name: mcp_credential(name, key) or hidden(name, key) for name, key in keys.items()
            }
        else:
            # With every permission of its App, because GitHub counts an approval only from a bot that
            # is allowed to write.
            access = {"type": "static_bearer", "mcp_server_url": GITHUB_TOOLS}
            secrets = {"github": {**access, "token": bot.token()}}
        for name, auth in secrets.items():
            agents.vaults.credentials.create(self.vault, name=name, auth=auth)
        session = agents.sessions.create(
            agent={
                "model": self.model,
                "reasoning": {"effort": "medium"},
                "instructions": prompt,
                "tools": tools,
                # Copies of the worker count towards the cost of its session.
                "multi_agent": {"enabled": kind == "worker"},
            },
            environment=environment(kind, bot.repo, commit, self.file),
            input=text,
            review="auto_review",  # OpenAI checks what needs an approval, and can refuse it
            spend_control={"limit": self.limit},
            vault_ids=[self.vault],
        )
        self.id, self.container = session.id, session.environment.id
        self.check_limit(session)

    def check_limit(self, session) -> None:
        if session.spend_control.limit != self.limit:
            raise FactoryError("OpenAI did not accept the limit on what this agent may cost")

    def wake(self, text: str, cents: int) -> str:
        """Continue the worker's session, with what is new on GitHub in its `origin`."""
        sessions = self.client.beta.agents.sessions
        self.limit = cents
        self.check_limit(sessions.update(self.id, spend_control={"limit": cents}))
        self.tell(f"{self.send_news()}{text}")
        return self.finish()

    def tell(self, text: str) -> None:
        self.said = None
        content = [{"type": "input_text", "text": text}]
        message = {"type": "message", "role": "user", "content": content}
        event = {"type": "agent.session.input.message", "input": [message]}
        self.client.beta.agents.sessions.events.create(self.id, events=[event])

    def finish(self) -> str:
        """Wait until the agent stops, and return DONE or why it stopped early."""
        stopped = self.wait()
        if self.kind == "worker" and stopped == DONE:
            try:
                self.hand_over()
            except FactoryError as error:
                stopped = f"its work did not get to GitHub: {error}"
        github.report(f"The {self.kind} stopped: {stopped}. Cost: ${self.cents() / 100:.2f}")
        if self.kind == "worker" and SETTINGS.agents.worker_mcps:
            github.report(self.lookups())
        return stopped

    def lookups(self) -> str:
        """What the log says about `worker_mcps`."""
        items = self.client.beta.agents.sessions.items.list(self.id)
        calls = [
            item
            for item in items
            if item.type == "mcp_call" and item.server_label in SETTINGS.agents.worker_mcps
        ]
        failed = [call.server_label for call in calls if call.error or call.status != "completed"]
        return lookups([call.server_label for call in calls], failed)

    def wait(self) -> str:
        agents = self.client.beta.agents
        deadline = time.monotonic() + MAX_MINUTES * 60
        while time.monotonic() < deadline:
            time.sleep(20)
            session = agents.sessions.retrieve(self.id)
            if session.status in ("failed", "budget_reached"):
                return session.error or session.status
            # "idle" can also mean that the container is not ready, so only a turn shows the end.
            turns = agents.sessions.turns.list(self.id, order="desc")
            turn = next((turn for turn in turns if not turn.subagent_id), None)
            if turn and turn.id == self.last_turn:
                continue  # it has not seen the newest message yet
            if turn is None:
                if agents.environments.retrieve(session.environment.id).status == "failed":
                    return "its container did not start"
            elif turn.status == "completed":
                self.last_turn = turn.id
                return DONE
            elif turn.status in ("failed", "cancelled"):
                return turn.error.code if turn.error else turn.status
            if answers := [self.reply_to(action) for action in self.new(session.required_actions)]:
                agents.sessions.events.create(self.id, events=answers)
        agents.sessions.events.create(self.id, events=[{"type": "agent.session.input.cancel"}])
        return "time ran out"

    def new(self, actions: list) -> list:
        """What the session waits for. It can still show a call that already has its answer."""
        calls = [a for a in actions if a.type == "function_call" and a.call_id not in self.answered]
        self.answered |= {call.call_id for call in calls}
        return calls + [a for a in actions if a.type == "mcp_approval_request"]

    def reply_to(self, action) -> dict:
        if action.type == "mcp_approval_request":  # Nobody can approve a call here.
            answer = {"type": "mcp_tool_call", "decision": "deny"}
            kind = "agent.session.input.mcp_approval_request_result"
            return {"type": kind, "request_id": action.request_id, "response": answer}
        answer = {"type": "agent.session.input.tool_result"}
        answer |= {"call_id": action.call_id, "turn_id": action.turn_id}
        try:
            return {**answer, "success": True, "output": self.call(action.name, action.arguments)}
        except FactoryError as error:
            return {**answer, "success": False, "error": str(error)}

    # What the worker does on GitHub. All of it comes from a container that can run anything, so
    # nothing here trusts it: GitHub's rules hold for its bot, and checks.py looks at the change.

    def call(self, name: str, fields: object) -> str:
        """Run one of the worker's tools."""
        types = {"string": str, "integer": int}
        tool = next((t for t in WORKER_TOOLS if t.get("name") == name), None)
        if self.kind != "worker" or not tool:
            raise FactoryError("there is no such tool")
        wanted = {f: types[k["type"]] for f, k in tool["parameters"]["properties"].items()}
        if not isinstance(fields, dict) or {f: type(v) for f, v in fields.items()} != wanted:
            raise FactoryError(f"it needs exactly these fields: {', '.join(wanted)}")
        if name == "create_pull_request":
            if not self.has_output():
                raise FactoryError(
                    f"your push did not write {OUTPUT}, which is what gets to GitHub. Push to "
                    f"`origin` and look at what it prints. If the file is still not there, run "
                    f"`git -C {COPY} bundle create {OUTPUT} --branches='factory-agent/*' --not main`. "
                    "Then call this again"
                )
            self.to_open = fields
            return "This program opens it when you stop, from what you have pushed by then."
        path = f"pulls/{fields['pull_request']}/comments/{fields['comment']}/replies"
        self.post(path, body=fields["body"])
        return "Done."

    def post(self, path: str, *more: str, **fields: str) -> None:
        texts = [word for name, text in fields.items() for word in ("-f", f"{name}={text}")]
        # In a private repository, only a token that can read the branch may open the pull request.
        token = self.bot.token(pull_requests="write", contents="read")
        github.as_bot(token, "gh", "api", f"repos/{self.bot.repo}/{path}", *texts, *more)

    def git(self, *words: str) -> str:
        return github.run("git", "-C", str(self.copy), *words)

    def tips(self) -> dict[str, str]:
        """The newest commit of each branch in our copy, which is what the container started from."""
        listed = self.git("for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")
        return dict(line.split() for line in listed.splitlines())

    def hand_over(self) -> None:
        """Push the worker's commits to GitHub, and open the pull request that it asked for."""
        before, pull = self.tips(), self.to_open
        bundle = github.wait_for(self.output, minutes=1)
        if pull and not bundle:
            bundle = self.ask_for_output()
        self.to_open = None
        if bundle:
            # Only into Git's store, so nothing the agent wrote is on disk where it could run. Git
            # checks each object, and refuses a branch that lost a commit.
            take = ("-c", "fetch.fsckObjects=true", "fetch", "--quiet", "--no-tags")
            self.git(*take, str(bundle), f"{BRANCHES}:{BRANCHES}")
            changed = [f"{ref}:{ref}" for ref, tip in self.tips().items() if before.get(ref) != tip]
            if changed:
                # Git asks `gh` for the token, which takes it from GH_TOKEN.
                origin, token = self.origin(), self.bot.token(contents="write")
                push = ("git", "-C", str(self.copy), "push", "--quiet", origin, *changed)
                github.as_bot(token, *push)
        if pull:
            if f"refs/heads/{pull['branch']}" not in self.tips():
                raise FactoryError(
                    f"nothing arrived for {pull['branch']!r}. OpenAI published: {self.published()}"
                )
            texts = {"title": pull["title"], "head": pull["branch"], "body": pull["body"]}
            self.post("pulls", "-F", "draft=true", base="main", **texts)

    def origin(self) -> str:
        return github.run("git", "remote", "get-url", "origin")

    def output(self) -> Path | None:
        """What the worker pushed in its last turn, once OpenAI has published it."""
        artifacts = self.client.beta.agents.sessions.artifacts
        for found in artifacts.list(self.id):
            if found.turn_id == self.last_turn and found.path == OUTPUT:
                if found.size_bytes > MAX_OUTPUT:
                    raise FactoryError("its commits are too large")
                file = Path(self.temporary.name, "branches.bundle")
                file.write_bytes(artifacts.content(found.id, session_id=self.id).content)
                return file
        return None

    def files(self) -> list[File]:
        """The screenshots that the worker saved. The newest of each name counts."""
        artifacts = self.client.beta.agents.sessions.artifacts
        folder = Path(OUTPUT).parent / screenshots.FOLDER
        newest = {a.path: a for a in artifacts.list(self.id, order="asc")}
        return [
            File(
                Path(path).name,
                found.size_bytes,
                lambda found=found: artifacts.content(found.id, session_id=self.id).content,
            )
            for path, found in newest.items()
            if Path(path).parent == folder
        ]

    def has_output(self) -> bool:
        """Whether the container has the worker's commits in the folder that OpenAI publishes."""
        from openai import OpenAIError

        folder, files = str(Path(OUTPUT).parent), self.client.beta.agents.environments.files
        try:
            return any(file.path == OUTPUT for file in files.list(self.container, path=folder))
        except OpenAIError:
            return True  # it shows when the worker stops

    def ask_for_output(self) -> Path | None:
        """Get the file again. A worker can take it for a leftover and delete it before it stops."""
        said = self.last_message()
        self.tell(
            f"Your commits did not arrive, because OpenAI did not publish `{OUTPUT}`. Run this:\n\n"
            f"```bash\ngit -C {COPY} bundle create {OUTPUT} --branches='factory-agent/*' --not main\n"
            "```\n\nDo nothing else, and leave the file there. Then say in one sentence what had "
            "happened to it."
        )
        if (stopped := self.wait()) != DONE:
            raise FactoryError(f"asked for its commits again, it stopped: {stopped}")
        github.report(f"The worker had to write its commits again: {self.last_words()}")
        self.said = said
        return github.wait_for(self.output, minutes=3)

    def published(self) -> str:
        found = self.client.beta.agents.sessions.artifacts.list(self.id)
        files = [f"{a.path} ({a.size_bytes} bytes, {a.turn_id})" for a in found]
        return f"{', '.join(files) or 'nothing'}; its last turn was {self.last_turn}"

    def send_news(self) -> str:
        """Put what is new on GitHub into the container, and return how the worker gets it."""
        before = self.tips()
        branches = ("+refs/heads/main:refs/heads/main", f"+{BRANCHES}:{BRANCHES}")
        self.git("fetch", "--quiet", "--no-tags", self.origin(), *branches)
        changed = [ref for ref, tip in self.tips().items() if before.get(ref) != tip]
        if not changed:
            return ""
        self.updates += 1
        file, name = Path(self.temporary.name, "news.bundle"), f"news-{self.updates}.bundle"
        known = [f"^{tip}" for tip in set(before.values())]
        self.git("bundle", "create", "--quiet", str(file), *changed, *known)
        self.client.beta.agents.environments.files.create(
            self.container,
            type="inline",
            path=f"/workspace/{name}",
            data=base64.b64encode(file.read_bytes()).decode(),
        )
        return (
            "GitHub has new commits. Get them into your `origin` before anything else:\n\n"
            f"```bash\ngit -C {COPY} fetch /workspace/{name} '+refs/heads/*:refs/heads/*'\n```\n\n"
        )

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
        if self.said is not None:
            return self.said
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
        self.temporary.cleanup()
        agents = self.client.beta.agents
        for delete, what in (
            (agents.vaults.delete, self.vault),
            (agents.sessions.delete, self.id),
            (self.client.files.delete, self.file),
        ):
            if what:
                with contextlib.suppress(Exception):  # so that the others are still deleted
                    delete(what)
