"""Run a reviewer with Claude Code, here in the job on GitHub Actions.

It is paid with the limits of a person's Claude plan, through a token that `claude setup-token`
makes. The other platforms are paid through an account for programs.

This job can act as both bots, so the reviewer here can only read. It has no commands, no network and
no GitHub token, and it sees one folder that this program fills. Its answer is the review, and the
program submits that as the reviewer's bot. A worker needs commands, so it cannot run here.
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

from light_factory.agents.reviewer import claude_gha as reviewer
from light_factory.helpers import packages
from light_factory.helpers.bots import Bot
from light_factory.platforms.common import DONE, addition, instructions
from shared import github, lockfiles
from shared.settings import FactoryError

KEY = "CLAUDE_CODE_OAUTH_TOKEN"
TOKEN = ""  # The program moves it here from the environment, so no other command can see it.
MAX_MINUTES = 50
MAX_RELEASES = 40  # how many versions of packages the reviewer gets to read

# Claude Code itself, for the runners of GitHub. A new version needs its hash from
# `npm view @anthropic-ai/claude-code-linux-x64@<version> dist.integrity`.
VERSION = "2.1.358"
PROGRAM = (
    "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/-/"
    f"claude-code-linux-x64-{VERSION}.tgz",
    "sha512-hJzq7K+oWwLZAe6VlpCAvk2WE3ZQKybzSveBE3a+9VD5ICQHkoc+J5wu1aiabJuTafMImHES9i9CQYI6LfF1KA==",
)

TEXT = {"type": "string", "minLength": 1}
COMMENT = {"path": TEXT, "line": {"type": "integer", "minimum": 1}, "body": TEXT}
EVENTS = ["APPROVE", "REQUEST_CHANGES", "COMMENT"]
REVIEW = {
    "event": {"type": "string", "enum": EVENTS},
    "body": TEXT,
    "comments": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": COMMENT,
            "required": [*COMMENT],
            "additionalProperties": False,
        },
    },
}
SCHEMA = {
    "type": "object",
    "properties": REVIEW,
    "required": [*REVIEW],
    "additionalProperties": False,
}


@functools.cache
def program() -> Path:
    """Claude Code, checked against its hash before it can run."""
    for name, _, read in packages.members(packages.download(*PROGRAM)):
        if name == "package/claude":
            file = Path(tempfile.mkdtemp()) / "claude"
            file.write_bytes(read())
            file.chmod(0o755)
            return file
    raise FactoryError(f"Claude Code {VERSION} has no program in it")


def command(cents: int, system: Path, model: str) -> list[str]:
    return [
        str(program()),
        "--print",
        # Takes away commands and the web, keeps the file tools inside the folder where it starts,
        # and ignores the settings, hooks and servers that a repository brings along.
        "--restricted",
        *("--tools", ",".join(reviewer.TOOLS)),
        *("--permission-mode", "dontAsk"),  # refuse what would need a person
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        *("--model", model),
        *("--effort", reviewer.EFFORT),
        *("--max-budget-usd", f"{cents / 100:.2f}"),
        *("--system-prompt-file", str(system)),
        *("--output-format", "json"),
        *("--json-schema", json.dumps(SCHEMA)),
    ]


def environment(home: Path) -> dict[str, str]:
    """All that Claude Code gets to know, so nothing about the bots."""
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        KEY: TOKEN,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        # Or else it takes the CLAUDE.md or AGENTS.md beside a file as instructions, even in a
        # package that a stranger wrote.
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    }


class Agent:
    """A reviewer, at work in a process of its own."""

    ROLES = ("reviewer",)
    MODELS = ("claude-opus-5-6", "claude-sonnet-5-6")
    NEEDS = (KEY,)
    HIDES_KEYS = False
    MCPS = {}

    def __init__(
        self, kind: str, bot: Bot, commit: str, title: str, text: str, cents: int, model: str
    ):
        self.kind, self.bot, self.text, self.spent = kind, bot, text, cents
        self.said, self.process = "", None
        # The program wrote this first line, and what others wrote only comes later.
        asked = re.match(
            r"Review pull request (\d+) in `[^`]+`.*? the commit to review is `(\w+)`", text
        )
        if not asked:
            raise FactoryError("the reviewer's task does not start with a pull request")
        self.number, self.commit = asked.groups()
        self.temporary = tempfile.TemporaryDirectory()
        try:
            self.start(commit, cents, model)
        except BaseException:
            self.close()
            raise
        github.report(f"The {kind} is at work with Claude Code in this job: {title}")

    def start(self, base: str, cents: int, model: str) -> None:
        top = Path(self.temporary.name)
        work, home = top / "work", top / "home"
        work.mkdir()
        home.mkdir()
        self.prepare(work, base, top / "copy.git")
        system = top / "system.md"
        system.write_text(
            instructions(self.kind, self.bot.repo) + addition(self.kind, "claude_gha")
        )
        (top / "text.md").write_text(self.text)
        with (
            (top / "text.md").open() as text,
            (top / "answer.json").open("w") as answer,
            (top / "errors.txt").open("w") as errors,
        ):
            self.process = subprocess.Popen(
                command(cents, system, model),
                cwd=work,
                env=environment(home),
                stdin=text,
                stdout=answer,
                stderr=errors,
            )

    # What the reviewer gets to read

    def prepare(self, work: Path, base: str, copy: Path) -> None:
        """Write both sides of the change and their packages into files. Nothing of it runs."""
        origin = github.run("git", "remote", "get-url", "origin")
        github.run(
            "git", "clone", "--bare", "--single-branch", "--branch", "main", origin, str(copy)
        )

        def git(*words: str, **options) -> str:
            return github.run("git", "-C", str(copy), *words, **options)

        git("fetch", "origin", self.commit)
        for name, at in (("main", base), ("change", self.commit)):
            # Not `git archive`, which leaves out what `.gitattributes` tells it to.
            index = {"GIT_INDEX_FILE": str(copy / f"index-{name}")}
            git("read-tree", at, env=index)
            (work / name).mkdir()
            # A link becomes a small file with its target, so that none leads out of the folder.
            tree = ("-c", "core.symlinks=false", f"--work-tree={work / name}")
            git(*tree, "checkout-index", "--all", env=index)
        locks = ("*uv.lock", "pnpm-lock.yaml")
        code = (".", *(f":!{lock}" for lock in locks))
        for name, paths in (("change", code), ("lockfiles", locks)):
            output = f"--output={work / name}.diff"
            git("diff", "--no-ext-diff", "--no-textconv", output, base, self.commit, "--", *paths)
        if reviewed := self.reviewed():
            try:
                git("fetch", "origin", reviewed)
                since = (self.commit, f"^{reviewed}", f"^{base}", "--", *code)
                git("log", "-p", "--remerge-diff", f"--output={work / 'new.diff'}", *since)
            except FactoryError:  # GitHub can lack it, and then the whole change is reviewed.
                pass
        self.unpack(work, base, git)

    def reviewed(self) -> str | None:
        """The newest commit that the reviewer's bot has reviewed before.

        A heading like this is always our own, because the program quotes what others wrote.
        """
        name = re.escape(self.bot.name)
        found = re.findall(rf"^## {name}, review of `(\w+)`$", self.text, re.MULTILINE)
        return found[-1] if found else None

    def unpack(self, work: Path, base: str, git) -> None:
        """Put every version that the lockfiles add or remove into `packages`."""
        releases = set()
        for path in lockfiles.LOCKS:
            old, new = (
                lockfiles.locked(path, git("show", f"{at}:{path}") + "\n")
                for at in (base, self.commit)
            )
            kind = "npm" if path.endswith("pnpm-lock.yaml") else "pypi"
            releases |= {(kind, path, *release) for release in old ^ new}
        # The same release can be in more than one lockfile.
        unique = {(kind, name, release): path for kind, path, name, release in sorted(releases)}
        # First those that the task names, and both versions of one together.
        order = sorted(unique, key=lambda r: (f"`{r[1]}`" not in self.text, r))
        notes = []
        for kind, name, release in order[:MAX_RELEASES]:
            folder = work / "packages" / kind / f"{name.replace('/', '+')}@{release}"
            try:
                left_out = packages.save(unique[kind, name, release], name, release, folder)
            except Exception as error:  # Such as a project of our own, or a broken archive.
                left_out = [f"everything, because {github.explain(error)}"]
            notes += [f"{kind} {name} {release}: {what}" for what in left_out]
        notes += [f"{' '.join(r)}: everything, there were too many" for r in order[MAX_RELEASES:]]
        (work / "packages.txt").write_text("\n".join(notes or ["Nothing is missing."]) + "\n")

    # What comes back

    def finish(self) -> str:
        """Wait until the reviewer stops, submit its review, and return DONE or why there is none."""
        stopped = self.wait()
        spent = f"${self.spent / 100:.2f}"
        github.report(
            f"The {self.kind} stopped: {stopped}. It used the Claude plan. At the prices of the API, "
            f"that is up to {spent}"
        )
        return stopped

    def wait(self) -> str:
        try:
            self.process.wait(timeout=MAX_MINUTES * 60)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            return "time ran out"
        top = Path(self.temporary.name)
        try:
            answer = json.loads((top / "answer.json").read_text())
        except ValueError:
            self.said = (top / "errors.txt").read_text()
            return f"Claude Code failed with code {self.process.returncode}"
        self.spent = min(self.spent, math.ceil(answer.get("total_cost_usd", 0) * 100))
        self.said = str(answer.get("result") or "")
        if answer.get("is_error") or self.process.returncode:
            return str(answer.get("terminal_reason") or answer.get("subtype") or "error")
        if not (review := answer.get("structured_output")):
            return "it gave no review"
        self.said = review["body"]
        self.submit(review)
        return DONE

    def submit(self, review: dict) -> None:
        """Submit the review as the reviewer's bot."""
        if review["event"] not in EVENTS:
            raise FactoryError(f"the reviewer answered with {review['event']!r}")
        path = f"repos/{self.bot.repo}/pulls/{self.number}/reviews"
        file = Path(self.temporary.name) / "review.json"

        def send(body: str, comments: list[dict]) -> None:
            fields = {"commit_id": self.commit, "event": review["event"], "body": body}
            file.write_text(json.dumps({**fields, "comments": comments}))
            # With every permission of its App, because GitHub counts an approval only from a bot
            # that is allowed to write.
            github.as_bot(self.bot.token(), "gh", "api", path, "--input", str(file))

        comments = [{**comment, "side": "RIGHT"} for comment in review["comments"]]
        try:
            send(review["body"], comments)
        except FactoryError:
            if not comments:
                raise
            # GitHub refuses all of it when one line is not in the diff.
            listed = [f"**{c['path']}, line {c['line']}:** {c['body']}" for c in comments]
            send("\n\n".join([review["body"], *listed]), [])

    def wake(self, text: str, cents: int) -> str:
        raise FactoryError("a reviewer in this job cannot be woken")

    def cents(self) -> int:
        """What it would have cost at the API, or its limit while nobody knows.

        A plan has no price for one review. This still counts towards the limit of the task, which
        is what stops an agent that goes in circles.
        """
        return self.spent

    def last_message(self) -> str:
        return self.said

    def last_words(self) -> str:
        """The start of what it said, for when it did not do its part."""
        return " ".join(self.said.split())[:500] or "it said nothing"

    def close(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self.temporary.cleanup()
