"""Offline checks for a reviewer that runs in the job, with a stand-in for Claude Code."""

import base64
import hashlib
import io
import json
import re
import sys
import tarfile
import zipfile

import pytest
from test_agent_task import (  # noqa: F401 - the fixtures
    REVIEWER,
    UPGRADE,
    asked_owner,
    cloud,
    hub,
    published,
    repositories,
    why_it_failed,
)

from light_factory import agent_task
from light_factory.helpers import packages
from light_factory.platforms import claude, claude_gha
from shared import github, lockfiles
from shared.settings import SETTINGS, FactoryError

FINE = {"event": "APPROVE", "body": "I read it.", "comments": []}
# Writes down what it got, keeps what it could read, and answers.
STAND_IN = """#!{python}
import json, os, pathlib, shutil, sys, time
notes = pathlib.Path({notes!r})
number = len(list(notes.glob("call-*")))
call = notes / f"call-{{number}}"
shutil.copytree(".", call / "work")
got = {{"words": sys.argv[1:], "env": dict(os.environ), "text": sys.stdin.read()}}
got["system"] = open(sys.argv[sys.argv.index("--system-prompt-file") + 1]).read()
(call / "got.json").write_text(json.dumps(got))
answer = json.loads((notes / "answers.json").read_text())[number]
time.sleep(answer.pop("sleep", 0))
code = answer.pop("exit", 0)
print(answer.pop("print", None) or json.dumps(answer))
sys.exit(code)
"""


def answers(review: dict | None = None, **more) -> dict:
    done = {"is_error": False, "subtype": "success", "total_cost_usd": 0.411, "result": "{}"}
    return {**done, **({"structured_output": review} if review else {}), **more}


class Reviewer:
    """What the stand-in got, and what the program sent to GitHub for it."""

    def __init__(self, notes, hub):  # noqa: F811
        self.notes, self.hub = notes, hub
        self.refuses_lines = False  # as GitHub does when a line is not in the diff
        self.sent: list[dict] = []
        self.tokens: list[str] = []
        self.answers(answers(FINE))

    def answers(self, *all_of_them: dict) -> None:
        (self.notes / "answers.json").write_text(json.dumps(all_of_them))

    def got(self, number: int = 0) -> dict:
        return json.loads((self.notes / f"call-{number}/got.json").read_text())

    def read(self, path: str, number: int = 0) -> str:
        return (self.notes / f"call-{number}/work" / path).read_text()

    def run(self, *command, env=None, **options):
        match command:
            case ("gh", "api", "repos/owner/repo/pulls/9/reviews", "--input", file):
                with open(file) as body:
                    review = json.load(body)
                self.sent.append(review)
                self.tokens.append(env["GH_TOKEN"])
                if self.refuses_lines and review["comments"]:
                    raise FactoryError("Line could not be resolved")
                state = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}
                lines = [(c["path"], c["line"], c["body"]) for c in review["comments"]]
                self.hub.submits(state.get(review["event"], "COMMENTED"), *lines)("")
                self.hub.reviews[-1]["body"] = review["body"]
                return ""
        return self.hub.run(*command, env=env, **options)


@pytest.fixture
def reviewer(cloud, hub, monkeypatch, tmp_path):  # noqa: F811
    notes = tmp_path / "notes"
    notes.mkdir()
    program = tmp_path / "claude"
    program.write_text(STAND_IN.format(python=sys.executable, notes=str(notes)))
    program.chmod(0o755)
    monkeypatch.setattr(claude_gha, "program", lambda: program)
    monkeypatch.setattr(claude_gha, "TOKEN", "")
    monkeypatch.setenv(claude_gha.KEY, "of-the-plan")
    monkeypatch.setattr(SETTINGS.agents, "reviewer", "claude-gha")

    def save(path, name, release, folder):
        folder.mkdir(parents=True)
        (folder / "code").write_text(f"{name} {release}")
        return []

    monkeypatch.setattr(packages, "save", save)
    reviewer = Reviewer(notes, hub)
    monkeypatch.setattr(github, "run", reviewer.run)
    cloud.turns["worker"] = [hub.works(UPGRADE)]
    return reviewer


def test_a_reviewer_on_the_plan_can_approve_a_change(reviewer, hub, cloud, capsys):  # noqa: F811
    assert agent_task.main() == 0
    assert len(hub.merges) == 1 and len(cloud.sent("/v1/sessions")) == 1, "only the worker"
    (sent,) = reviewer.sent
    assert (sent["event"], sent["body"], sent["comments"]) == ("APPROVE", "I read it.", [])
    assert hub.merges[0]["sha"] == sent["commit_id"]
    (token,) = reviewer.tokens
    assert cloud.tokens[token] == {"repositories": ["repo"]} and "reviewer" in token
    assert "The reviewer stopped: done." in capsys.readouterr().out


def test_the_reviewer_can_only_read(reviewer):
    assert agent_task.main() == 0
    got = reviewer.got()
    words = got["words"]
    assert "--restricted" in words and "--strict-mcp-config" in words
    options = dict(zip(words, words[1:], strict=False))
    assert options["--tools"] == "Read,Grep,Glob"
    assert options["--permission-mode"] == "dontAsk"
    assert options["--max-budget-usd"] == "4.00", "the rest of the worker's $5"
    # It knows the token of the plan, and nothing about the bots or the job.
    names = {"PATH", "HOME", claude_gha.KEY, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"}
    # Python and the shell can add some of their own.
    own = {"LC_CTYPE", "PWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING"}
    assert got["env"].keys() - own == names | {"CLAUDE_CODE_DISABLE_CLAUDE_MDS"}
    assert got["env"][claude_gha.KEY] == "of-the-plan"
    assert "of-the-plan" not in json.dumps(words) and "token-" not in json.dumps(got)


@pytest.mark.parametrize(
    ("setting", "model"),
    [("claude-gha", "claude-opus-5-6"), ("claude-gha/claude-sonnet-5-6", "claude-sonnet-5-6")],
)
def test_the_settings_can_name_the_model(reviewer, monkeypatch, setting, model):
    monkeypatch.setattr(SETTINGS.agents, "reviewer", setting)
    assert agent_task.main() == 0
    words = reviewer.got()["words"]
    assert words[words.index("--model") + 1] == model


def test_no_other_command_sees_the_token(reviewer, monkeypatch):
    seen = []

    def run(*command, **options):
        seen.append(claude_gha.KEY in github.os.environ)
        return reviewer.run(*command, **options)

    monkeypatch.setattr(github, "run", run)
    assert agent_task.main() == 0
    assert seen and not any(seen)


def test_it_gets_both_sides_and_the_packages(reviewer):
    assert agent_task.main() == 0
    assert '"webby": "^1.4.1"' in reviewer.read("main/package.json")
    assert '"webby": "^2.0.0"' in reviewer.read("change/package.json")
    assert '+  "devDependencies": {"webby": "^2.0.0"}' in reviewer.read("change.diff")
    assert "pnpm-lock.yaml" not in reviewer.read("change.diff")
    assert "webby@2.0.0" in reviewer.read("lockfiles.diff")
    assert reviewer.read("packages/npm/webby@1.4.1/code") == "webby 1.4.1"
    assert reviewer.read("packages/npm/webby@2.0.0/code") == "webby 2.0.0"
    assert reviewer.read("packages.txt") == "Nothing is missing.\n"
    assert not (reviewer.notes / "call-0/work/new.diff").exists()
    assert "Review pull request 9" in reviewer.got()["text"]


def test_a_link_in_the_repository_leads_nowhere(reviewer, hub):  # noqa: F811
    (hub.sandbox / "notes").symlink_to("/etc/hosts")
    hub.push({}, "main")
    hub.git("pull", "-q", "origin", "main", cwd=hub.checkout)
    assert agent_task.main() == 0
    assert reviewer.read("main/notes") == reviewer.read("change/notes") == "/etc/hosts"


def test_a_second_review_gets_what_is_new(reviewer, hub, cloud):  # noqa: F811
    line = {"path": "package.json", "line": 3, "body": "Move the code too."}
    asks = {"event": "REQUEST_CHANGES", "body": "Not yet.", "comments": [line]}
    reviewer.answers(answers(asks), answers(FINE))
    cloud.turns["worker"].append(hub.works({"app.py": "import webby.two\n"}))
    assert agent_task.main() == 0
    assert reviewer.sent[0]["comments"] == [{**line, "side": "RIGHT"}]
    assert "Move the code too." in cloud.messages(1)[1]
    new = reviewer.read("new.diff", 1)
    assert "+import webby.two" in new and "devDependencies" not in new
    assert len(hub.merges) == 1


def test_a_line_outside_the_diff_goes_into_the_text(reviewer, hub):  # noqa: F811
    line = {"path": "gone.py", "line": 7, "body": "This is missing."}
    reviewer.answers(answers({"event": "COMMENT", "body": "Look.", "comments": [line]}))
    reviewer.refuses_lines = True
    assert agent_task.main() == 0
    assert [len(review["comments"]) for review in reviewer.sent] == [1, 0]
    assert reviewer.sent[1]["body"] == "Look.\n\n**gone.py, line 7:** This is missing."
    assert "- the reviewer leaves it to you, and its review says why\n" in asked_owner(hub)


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (
            answers(is_error=True, exit=1, terminal_reason="api_error", result="No plan left."),
            "(api_error): No plan left.",
        ),
        (answers(subtype="error_max_budget_usd", is_error=True), "(error_max_budget_usd): {}"),
        (answers(result="I cannot."), "(it gave no review): I cannot."),
        ({"print": "Killed", "exit": 9}, "(Claude Code failed with code 9): it said nothing"),
    ],
)
def test_the_owner_decides_without_a_review(reviewer, hub, answer, why):  # noqa: F811
    reviewer.answers(answer)
    assert agent_task.main() == 0
    assert f"- the reviewer submitted no review {why}\n" in asked_owner(hub)
    assert reviewer.sent == [] and hub.merges == []


def test_a_reviewer_that_takes_too_long_is_stopped(reviewer, hub, monkeypatch):  # noqa: F811
    monkeypatch.setattr(claude_gha, "MAX_MINUTES", 0.02)
    reviewer.answers(answers(FINE, sleep=60))
    assert agent_task.main() == 0
    assert "time ran out" in asked_owner(hub) and reviewer.sent == []


def test_a_missing_token_stops_the_task_first(reviewer, cloud, monkeypatch):  # noqa: F811
    monkeypatch.setenv(claude_gha.KEY, "")
    assert agent_task.main() == 1
    needs = f"'claude-gha' needs these from the repository on GitHub: {claude_gha.KEY}"
    assert why_it_failed() == needs
    assert cloud.sent("/v1/sessions") == [], "before the worker costs anything"


def test_it_cannot_be_the_worker(reviewer, monkeypatch):
    """A worker runs commands, and this job holds the keys of the bots."""
    monkeypatch.setattr(SETTINGS.agents, "worker", "claude-gha")
    assert agent_task.main() == 1
    assert why_it_failed() == "'claude-gha' cannot run the worker yet, only the reviewer"


def test_the_earlier_review_has_to_be_from_the_bot():
    agent = object.__new__(claude_gha.Agent)
    agent.bot = type("Bot", (), {"name": REVIEWER})
    ours = f"## {REVIEWER}, review of `aaa`\n\n> No.\n\n## {REVIEWER}, review of `bbb`\n"
    fake = f"> ## {REVIEWER}, review of `ccc`\n## octocat, review of `ddd`\n"
    agent.text = ours + fake
    assert agent.reviewed() == "bbb"
    agent.text = fake
    assert agent.reviewed() is None


def test_both_kinds_of_claude_have_the_same_models():
    """But for the small one, which is for a worker in a test."""
    assert (*claude_gha.Agent.MODELS, "claude-haiku-5-5") == claude.Agent.MODELS


# --- The packages that it gets to read ---------------------------------------


def tar(*entries: tuple[str, bytes | None]) -> bytes:
    """An archive in the form of npm. An entry without content is a link."""
    file = io.BytesIO()
    with tarfile.open(fileobj=file, mode="w:gz") as archive:
        for name, content in entries:
            entry = tarfile.TarInfo(name)
            if content is None:
                entry.type, entry.linkname = tarfile.SYMTYPE, "/etc/passwd"
            entry.size = len(content or b"")
            archive.addfile(entry, io.BytesIO(content or b""))
    return file.getvalue()


def wheel(*entries: tuple[str, bytes]) -> bytes:
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return file.getvalue()


@pytest.mark.parametrize("pack", [tar, wheel])
def test_a_package_stays_in_its_folder(tmp_path, monkeypatch, pack):
    monkeypatch.setattr(packages, "MAX_FILE", 10)
    entries = [("a/b.js", b"ok"), ("../up", b"no"), ("/tmp/no", b"no"), ("big", b"x" * 11)]
    folder = tmp_path / "one"
    left_out = packages.unpack(pack(*entries, ("a/b.js/c", b"no")), folder)
    assert [str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file()] == [
        "one/a/b.js"
    ]
    assert left_out == ["../up", "/tmp/no", "big", "a/b.js/c"]


def test_a_package_cannot_bring_links(tmp_path):
    packages.unpack(tar(("link", None), ("link/x", b"no"), ("a", b"ok")), tmp_path)
    assert not any(path.is_symlink() for path in tmp_path.rglob("*"))
    assert (tmp_path / "a").read_text() == "ok"


def test_a_package_that_is_too_large_is_cut_off(tmp_path, monkeypatch):
    monkeypatch.setattr(packages, "MAX_RELEASE", 3)
    left_out = packages.unpack(tar(("a", b"12"), ("b", b"34"), ("c", b"5")), tmp_path)
    assert left_out == ["b and all files after it"]


def test_a_download_has_to_match_its_hash(monkeypatch):
    monkeypatch.setattr(packages, "get", lambda url: b"content")
    good = base64.b64encode(hashlib.sha512(b"content").digest()).decode()
    assert packages.download("https://x", f"sha512-{good}") == b"content"
    for wrong in (f"sha512-{good[::-1]}", f"sha1-{good}", ""):
        with pytest.raises(FactoryError):
            packages.download("https://x", wrong)


def test_a_server_reads_the_wheel_that_it_installs(monkeypatch):
    names = ("lib-1.tar.gz", "lib-1-py3-none-win_amd64.whl", "lib-1-py3-none-any.whl")
    files = {(f"https://files/{name}", "sha256:00ff"): "" for name in names}
    monkeypatch.setattr(lockfiles, "pypi_release", lambda name, release: files)
    assert packages.published("uv.lock", "lib", "1") == (f"https://files/{names[2]}", "sha256-AP8=")
    files.popitem()
    assert packages.published("uv.lock", "lib", "1")[0].endswith("lib-1.tar.gz")


def test_claude_code_is_locked_by_hash():
    url, integrity = claude_gha.PROGRAM
    assert url.startswith("https://registry.npmjs.org/@anthropic-ai/") and claude_gha.VERSION in url
    assert re.fullmatch(r"sha512-[\w+/]{86}==", integrity)
