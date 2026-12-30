"""Offline checks for an agent on Codex, against a stand-in for OpenAI."""

import base64
import contextlib
import json
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from openai.auth import _workload
from openai.types.beta.agents import session_create_params, session_update_params
from openai.types.beta.agents.environments import file_create_params
from openai.types.beta.agents.sessions import event_create_params
from openai.types.beta.agents.vaults import credential_create_params
from pydantic import TypeAdapter
from test_agent_task import (  # noqa: F401 - the fixtures
    BRANCH,
    PULL,
    REVIEWER,
    TITLE,
    UPGRADE,
    asked_owner,
    cloud,
    hub,
    published,
    repositories,
    why_it_failed,
)
from typing_extensions import is_typeddict

from light_factory import agent_task
from light_factory.helpers import screenshots
from light_factory.platforms import claude, codex
from shared.settings import SETTINGS, FactoryError

SHAPES = {  # what OpenAI's own package says about each body
    "/agents/sessions": session_create_params.SessionCreateParamsNonStreaming,
    "/agents/sessions/session_1": session_update_params.SessionUpdateParams,
    "/agents/sessions/session_1/events": event_create_params.EventCreateParams,
    "/vaults/vault_1/credentials": credential_create_params.CredentialCreateParams,
    "/agents/environments/environment_1/files": file_create_params.FileCreateParams,
}
for module in [m for name, m in sys.modules.items() if name.startswith("openai.types.beta")]:
    for kind in vars(module).values():
        if is_typeddict(kind):  # Without this, a name that OpenAI does not have would pass.
            kind.__pydantic_config__ = {"extra": "forbid"}
IDLE = {"status": "idle", "error": None, "required_actions": []}


class OpenAI:
    """A stand-in for the Agents API."""

    def __init__(self):
        self.requests: list[tuple[str, str, dict]] = []
        self.upload = b""
        self.act = lambda text: None  # what the reviewer does
        self.looks = [{}]  # what each look at the session finds; the last one repeats
        self.turns: list[dict] = [{"status": "completed"}]
        self.container = "connected"
        self.spend = {"consumed": 41}
        self.usage = None

    def answer(self, method: str, path: str, body: dict) -> dict:
        self.requests.append((method, path, body))
        if shape := SHAPES.get(path if method == "POST" else ""):
            TypeAdapter(shape).validate_python(body)
        match method, path:
            case "POST", "/files":
                return {"id": "file_1"}
            case "POST", "/vaults":
                return {"id": "vault_1"}
            case "POST", "/agents/sessions":
                self.act(body["input"])
                return self.session({})
            case "GET", "/agents/sessions/session_1":
                return self.session(self.looks.pop(0) if self.looks[1:] else self.looks[0])
            case "GET", "/agents/sessions/session_1/turns":
                found = self.turns.pop(0) if self.turns[1:] else self.turns[0]
                return {"data": [{"id": "turn_1", **found}] if found else [], "has_more": False}
            case "GET", "/agents/sessions/session_1/items":
                said = [("user", "input_text", "Go."), ("assistant", "output_text", "I\nsay why.")]
                items = [
                    {"id": f"item_{role}", "type": "message", "role": role}
                    | {"content": [{"type": kind, "text": text}]}
                    for role, kind, text in said
                ]
                return {"data": items, "has_more": False}
            case "GET", "/agents/environments/environment_1":
                return {"id": "environment_1", "status": self.container}
        return {"id": "credential_1"}

    def session(self, found: dict) -> dict:
        place = {"type": "openai_hosted", "id": "environment_1"}
        spend = {"limit": self.created()["spend_control"]["limit"], **self.spend}
        known = {"id": "session_1", "environment": place, "usage": self.usage}
        return {**known, "spend_control": spend, **IDLE, **found}

    def created(self) -> dict:
        (body,) = self.sent("/agents/sessions")
        return body

    def sent(self, path: str) -> list[dict]:
        return [body for method, to, body in self.requests if (method, to) == ("POST", path)]

    def deleted(self) -> list[str]:
        return [path for method, path, _ in self.requests if method == "DELETE"]


@contextlib.contextmanager
def served(openai, monkeypatch):
    exchanges = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            content = self.rfile.read(int(self.headers["Content-Length"] or 0))
            path = self.path.partition("?")[0]
            status = 401 if self.headers["Authorization"] != "Bearer for-an-hour" else 200
            if path == "/files" and self.command == "POST":
                openai.upload, content = content, b""
            try:
                answer = openai.answer(self.command, path, json.loads(content or "{}"))
            except Exception as error:  # Anything but a 400 would be tried again.
                answer, status = {"error": {"message": repr(error)}}, 400
            content = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_POST = do_DELETE = do_GET

        def log_message(self, *args):
            pass

    class SignIn(contextlib.nullcontext):
        def __enter__(self):
            return self

        def post(self, url, json, **options):
            exchanges.append(json)
            token = {"access_token": "for-an-hour", "expires_in": 3600}
            return SimpleNamespace(
                status_code=200, is_success=True, content=b"{}", json=lambda: token
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(_workload, "DefaultHttpx2Client", lambda **options: SignIn())
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("OPENAI_IDENTITY_PROVIDER_ID", "provider")
    monkeypatch.setenv("OPENAI_SERVICE_ACCOUNT_ID", "account")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    openai.exchanges = exchanges
    yield openai
    server.shutdown()
    server.server_close()


@pytest.fixture
def openai(monkeypatch, cloud, hub):  # noqa: F811
    """The worker runs on Claude and has done its part. The reviewer runs on Codex."""
    monkeypatch.setattr(SETTINGS.agents, "reviewer", "codex")
    cloud.turns["worker"] = [hub.works(UPGRADE)]
    with served(OpenAI(), monkeypatch) as openai:
        openai.act = hub.submits("APPROVED")
        yield openai


def test_a_reviewer_on_codex_can_approve_a_change(openai, hub, cloud, capsys):  # noqa: F811
    assert agent_task.main() == 0
    assert len(hub.merges) == 1 and len(cloud.sent("/v1/sessions")) == 1
    (exchange, *_) = openai.exchanges
    assert exchange["subject_token"] == "who-i-am for https://api.openai.com/v1"
    assert (exchange["identity_provider_id"], exchange["service_account_id"]) == (
        "provider",
        "account",
    )
    assert "The reviewer stopped: done. Cost: $0.42" in capsys.readouterr().out
    # The token and the copy of the code go. The owner can open the session for 30 days.
    assert openai.deleted() == ["/vaults/vault_1", "/files/file_1"]
    expires = {"anchor": "last_active_at", "minutes": 43200}
    assert openai.sent("/agents/sessions/session_1") == [{"expires_after": expires}]


def test_a_session_that_cannot_expire_is_deleted(openai, hub, monkeypatch):  # noqa: F811
    """OpenAI refuses the setting where it is not available, and the session would stay for ever."""
    known = openai.answer

    def answer(method, path, body):
        assert "expires_after" not in body
        return known(method, path, body)

    monkeypatch.setattr(openai, "answer", answer)
    assert agent_task.main() == 0
    assert "/agents/sessions/session_1" in openai.deleted()


def test_the_reviewer_can_do_as_little_as_on_claude(openai, hub, cloud):  # noqa: F811
    assert agent_task.main() == 0
    session, (credential,) = openai.created(), openai.sent("/vaults/vault_1/credentials")
    # The rest of the worker's $5, and OpenAI stops the agent there.
    assert session["spend_control"] == {"limit": 400}
    assert session["review"] == "auto_review" and session["vault_ids"] == ["vault_1"]
    agent, place = session["agent"], session["environment"]
    github_tools, web = agent["tools"]
    names = {
        tool["name"] for tool in claude.definition("reviewer", "o/r", "m")["tools"][1]["configs"]
    }
    assert set(github_tools["allowed_tools"]) == names and web["mode"] == "disabled"
    assert agent["multi_agent"] == {"enabled": False}
    # The same hosts as on Claude, so not GitHub.
    network = claude.environment("reviewer")["config"]["networking"]
    assert place["network"] == {
        "access": "restricted",
        "allowed_domains": network["allowed_hosts"],
    }
    # The token goes only to GitHub's tools. No other request has it, not even the container's.
    token = credential["auth"].pop("token")
    assert token.startswith("token-reviewer-") and cloud.tokens[token] == {"repositories": ["repo"]}
    assert credential["auth"]["mcp_server_url"] == github_tools["transport"]["server_url"]
    assert "token-" not in json.dumps(openai.requests)


@pytest.mark.parametrize("depth", [codex.DEPTH, 1])
def test_the_container_gets_the_repository(openai, hub, tmp_path, monkeypatch, depth):  # noqa: F811
    """Its setup and the commands in the reviewer's prompt work on what we send."""
    monkeypatch.setattr(codex, "DEPTH", depth)
    # Git ignores the depth for a folder, but not for an address.
    hub.git("remote", "set-url", "origin", hub.origin.as_uri(), cwd=hub.checkout)
    assert agent_task.main() == 0
    place = openai.created()["environment"]
    (file,) = place["files"]
    assert file == {"type": "file_id", "file_id": "file_1", "path": f"{codex.COPY}.tar"}
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    content = openai.upload.partition(b"filename=")[2].partition(b"\r\n\r\n")[2]
    content = content.partition(b"\r\n" + openai.upload.partition(b"\r\n")[0])[0]
    (workspace / "repository.git.tar").write_bytes(content)
    for step in place["setup_commands"]:
        command = step["command"].replace("/workspace", str(workspace))
        subprocess.run(command, shell=True, check=True, cwd=workspace)

    def git(*command):
        return subprocess.check_output(["git", *command], cwd=workspace / "repo", text=True)

    commit = re.search("commit to review is `(.*?)`", openai.created()["input"])[1]
    assert git("rev-parse", "HEAD").strip() == hub.start
    assert git("rev-parse", "--is-shallow-repository").strip() == (
        "true" if depth == 1 else "false"
    )
    git("fetch", "-q", "origin", BRANCH)
    assert codex.PREPARE not in json.dumps(place), "a reviewer only reads"
    assert git("diff", "--name-only", "HEAD", commit).split() == sorted(UPGRADE, key=str)


@pytest.mark.parametrize(
    ("look", "turn", "why"),
    [
        ({}, {"status": "failed", "error": {"code": "session_budget_exceeded", "message": ""}}, 0),
        ({"status": "budget_reached"}, {"status": "in_progress"}, "budget_reached"),
        ({"status": "failed", "error": "it broke"}, {"status": "in_progress"}, "it broke"),
        ({}, {"status": "cancelled"}, "cancelled"),
        ({}, {}, "its container did not start"),
    ],
)
def test_the_owner_decides_when_the_reviewer_stops_early(openai, hub, look, turn, why):  # noqa: F811
    openai.act, openai.looks, openai.turns = lambda text: None, [look], [turn]
    openai.container = "failed"
    assert agent_task.main() == 0
    why = why or "session_budget_exceeded"
    assert f"- the reviewer submitted no review ({why}): I say why.\n" in asked_owner(hub)


def test_a_session_without_a_turn_is_not_done(openai, hub):  # noqa: F811
    """Until its container is ready, a session is idle, as it is after its work."""
    openai.turns = [{}, {"status": "queued"}, {"status": "in_progress"}, {"status": "completed"}]
    assert agent_task.main() == 0
    assert len(openai.turns) == 1 and len(hub.merges) == 1


def test_a_call_that_needs_a_person_is_refused(openai, hub):  # noqa: F811
    asks = {"type": "mcp_approval_request", "request_id": "one"}
    openai.looks = [{"status": "requires_action", "required_actions": [asks]}, {}]
    openai.turns = [{"status": "waiting"}, {"status": "completed"}]
    assert agent_task.main() == 0
    ((answer,),) = [body["events"] for body in openai.sent("/agents/sessions/session_1/events")]
    assert (answer["request_id"], answer["response"]["decision"]) == ("one", "deny")


def test_a_reviewer_that_takes_too_long_is_stopped(openai, hub, monkeypatch):  # noqa: F811
    monkeypatch.setattr(codex, "MAX_MINUTES", 0)
    openai.act = lambda text: None
    assert agent_task.main() == 0
    (body,) = openai.sent("/agents/sessions/session_1/events")
    assert body == {"events": [{"type": "agent.session.input.cancel"}]}
    assert "time ran out" in asked_owner(hub)


@pytest.mark.parametrize(("consumed", "cost"), [(None, "0.60"), (57, "0.58")])
def test_the_tokens_show_the_cost_when_openai_does_not(openai, hub, capsys, consumed, cost):  # noqa: F811
    openai.spend = {"consumed": consumed}
    openai.usage = {
        "input_tokens": 440_000,
        "input_tokens_details": {"cached_tokens": 400_000},
        "output_tokens": 1_000,
        "output_tokens_details": {"reasoning_tokens": 500},
        "total_tokens": 441_000,
    }
    assert agent_task.main() == 0
    assert f"The reviewer stopped: done. Cost: ${cost}" in capsys.readouterr().out


def test_an_unknown_cost_counts_as_all_that_was_allowed(openai, hub, cloud, capsys):  # noqa: F811
    """The worker then gets no more money, because the task could go over its limit."""
    openai.spend = {"consumed": None}
    openai.act = hub.submits("CHANGES_REQUESTED", ("app.py", 1, "No."))
    assert agent_task.main() == 0
    assert "- this task has used up its $5, for the worker" in asked_owner(hub)
    assert "OpenAI does not say what the reviewer cost" in capsys.readouterr().out


def test_nothing_runs_without_a_limit(openai, hub):  # noqa: F811
    openai.spend = {"consumed": None, "limit": None}
    openai.act = lambda text: None
    assert agent_task.main() == 0
    assert "- OpenAI did not accept the limit" in asked_owner(hub)
    assert "/agents/sessions/session_1" in openai.deleted()


@pytest.mark.parametrize("missing", codex.Agent.NEEDS)
def test_a_missing_variable_stops_the_task_first(openai, hub, cloud, monkeypatch, missing):  # noqa: F811
    monkeypatch.setenv(missing, "")
    assert agent_task.main() == 1
    assert why_it_failed() == f"'codex' needs these from the repository on GitHub: {missing}"
    assert cloud.sent("/v1/sessions") == [], "before the worker costs anything"


@pytest.mark.parametrize(
    ("setting", "model"), [("codex", "gpt-6.3-astra"), ("codex/gpt-6.2-sol", "gpt-6.2-sol")]
)
def test_the_settings_can_name_the_model(openai, hub, monkeypatch, setting, model):  # noqa: F811
    monkeypatch.setattr(SETTINGS.agents, "reviewer", setting)
    assert agent_task.main() == 0
    assert openai.created()["agent"]["model"] == model


# --- The worker --------------------------------------------------------------


class Container(OpenAI):
    """OpenAI with a real folder for the container of a worker. The reviewer runs on Claude."""

    def __init__(self, folder):
        super().__init__()
        self.folder = folder
        self.works: list = []  # what the worker does with each message; it returns its calls
        self.told: list[str] = []
        self.turn, self.calls, self.files = 0, [], []
        self.results: list[dict] = []
        self.shown: dict[str, bytes] = {}  # its screenshots
        self.stopped: dict = {}  # how the session looks when it was stopped early

    def path(self, name: str):
        return self.folder / name.removeprefix("/workspace/")

    def sh(self, command: str, cwd="repo") -> str:
        command = command.replace("/workspace", str(self.folder))
        done = subprocess.run(
            command, shell=True, cwd=self.folder / cwd, capture_output=True, text=True
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    def commit(self, change: dict, branch: str = BRANCH) -> None:
        for name, text in change.items():
            (self.folder / "repo" / name).write_text(text)
        who = "-c user.name='worker-bot[bot]' -c user.email=t@t.invalid"
        self.sh(
            f"git add -A && git {who} commit -qm Work && git push -q origin HEAD:refs/heads/{branch}"
        )

    def begin(self, text: str) -> None:
        self.turn, self.files = self.turn + 1, []
        self.told.append(text)
        self.calls = self.works.pop(0)(text) or []

    def answer(self, method: str, path: str, body: dict) -> dict | bytes:
        if (method, path) == ("POST", "/agents/sessions"):
            self.folder.mkdir()
            content = self.upload.partition(b"filename=")[2].partition(b"\r\n\r\n")[2]
            content = content.partition(b"\r\n" + self.upload.partition(b"\r\n")[0])[0]
            self.path("/workspace/repository.git.tar").write_bytes(content)
            for step in body["environment"]["setup_commands"]:
                self.sh(step["command"], cwd=".")
            self.act = self.begin
        found = super().answer(method, path, body)
        match method, path.removeprefix("/agents/sessions/session_1"):
            case "POST", "/events":
                for event in body["events"]:
                    if event["type"].endswith("tool_result"):
                        self.results.append(event)
                        self.calls = [c for c in self.calls if c["call_id"] != event["call_id"]]
                    if event["type"].endswith("message"):
                        self.begin(event["input"][0]["content"][0]["text"])
            case "POST", "":
                if "spend_control" not in body:
                    return found
                self.stopped = {}
                return self.session({"spend_control": {**self.spend, **body["spend_control"]}})
            case "GET", "":
                return self.session({"required_actions": self.calls, **self.stopped})
            case "GET", "/turns":
                status = "waiting" if self.calls else "completed"
                turns = [{"id": "copy", "status": "completed", "subagent_id": "a"}]
                turns += [{"id": f"turn_{self.turn}", "status": status}]
                return {"data": turns, "has_more": False}
            case "GET", "/artifacts":
                made = self.path(codex.OUTPUT)
                known = {"path": codex.OUTPUT, "size_bytes": made.exists() and made.stat().st_size}
                listed = [{"id": "artifact_1", "turn_id": f"turn_{self.turn}", **known}]
                listed = listed if made.exists() else []
                for name, content in self.shown.items():
                    known = {"path": f"/workspace/outputs/{name}", "size_bytes": len(content)}
                    listed.append({"id": name.replace("/", "~"), "turn_id": "turn_1", **known})
                return {"data": listed, "has_more": False}
            case "GET", "/artifacts/artifact_1/content":
                return self.path(codex.OUTPUT).read_bytes()
            case "GET", content if content.startswith("/artifacts/"):
                return self.shown[content.split("/")[2].replace("~", "/")]
        if (method, path) == ("GET", "/agents/environments/environment_1/files"):
            made = [codex.OUTPUT] if self.path(codex.OUTPUT).exists() else []
            return {"data": [{"path": name} for name in made], "has_more": False}
        if path == "/agents/environments/environment_1/files":
            self.path(body["path"]).write_bytes(base64.b64decode(body["data"]))
        return found


def call(name: str, number: int = 1, **fields) -> dict:
    known = {"type": "function_call", "turn_id": "turn_1", "call_id": f"call_{number}"}
    return {**known, "name": name, "arguments": fields}


OPENS = call("create_pull_request", branch=BRANCH, title=TITLE, body="It moves.")


@pytest.fixture
def worker(monkeypatch, cloud, hub, tmp_path):  # noqa: F811
    """The worker runs on Codex, and the reviewer on Claude."""
    monkeypatch.setattr(SETTINGS.agents, "worker", "codex")
    # Git ignores the depth for a folder, but not for an address.
    hub.git("remote", "set-url", "origin", hub.origin.as_uri(), cwd=hub.checkout)
    cloud.turns["reviewer"] = [hub.submits("APPROVED")]
    with served(Container(tmp_path / "workspace"), monkeypatch) as container:
        yield container


def test_git_leaves_the_copy_alone_while_it_is_packed(hub, monkeypatch, tmp_path):  # noqa: F811
    """A fetch started Git's upkeep in the background, and `tar` failed because a file went away."""
    log = tmp_path / "log"
    monkeypatch.setenv("GIT_TRACE", str(log))
    (tmp_path / "copy").mkdir()
    codex.pack(str(tmp_path / "copy"))
    said = log.read_text()
    assert "fetch --depth" in said and "maintenance run" not in said


def test_a_worker_on_codex_gets_its_change_to_main(worker, hub, cloud):  # noqa: F811
    def work(text):
        assert worker.sh("git rev-parse HEAD") == hub.start
        worker.commit(UPGRADE)
        with pytest.raises(FactoryError):
            hub.git("rev-parse", "--verify", BRANCH)  # GitHub has nothing yet
        return [OPENS]

    worker.works = [work]
    assert agent_task.main() == 0
    assert len(hub.merges) == 1
    (pull,) = hub.pulls
    assert (pull["title"], pull["body"], pull["branch"]) == (TITLE, "It moves.", BRANCH)
    ((result,), (session,)) = worker.results, worker.sent("/agents/sessions")
    assert result["success"] and result["call_id"] == "call_1"
    assert "create_pull_request" in session["agent"]["instructions"]
    assert worker.deleted() == ["/vaults/vault_1", "/files/file_1"]


@pytest.mark.parametrize(
    ("script", "log"),
    [
        ("cat app.py; echo Ready", "import web\nReady\n"),
        ("echo No database >&2; exit 3", "No database\n"),
        (None, None),
    ],
)
def test_the_repository_prepares_the_container_of_a_worker(tmp_path, monkeypatch, script, log):
    """The worker starts in any case. OpenAI would not start it after a command that failed."""
    monkeypatch.setattr(codex, "PREPARED", str(tmp_path / "container.log"))
    repo = tmp_path / "repo"
    (repo / codex.FOLDER).mkdir(parents=True)
    (repo / "app.py").write_text("import web\n")
    if script:
        (repo / codex.PREPARE).write_text(script)
    *_, last = codex.environment("worker", "owner/repo", "abc", "file_1")["setup_commands"]
    command = last["command"].replace("/workspace", str(tmp_path))
    subprocess.run(command, shell=True, check=True, cwd=tmp_path)
    written = tmp_path / "container.log"
    assert (written.read_text() if written.exists() else None) == log


def test_the_example_prepares_a_container():
    """Its worker runs the script unless the settings are there, so both have to name the same file."""
    script = Path(codex.PREPARE)
    assert subprocess.run(["bash", "-n", script]).returncode == 0
    (settings,) = re.findall(r"^settings=(\S+)$", script.read_text(), re.MULTILINE)
    run = f"[ -f {settings} ] || bash {codex.PREPARE}\n. {settings}\n"
    assert run in script.with_name("worker.md").read_text()


def test_the_screenshots_of_a_worker_on_codex_get_into_the_pull_request(worker, hub, monkeypatch):  # noqa: F811
    monkeypatch.setattr(screenshots, "send", lambda *command: "abc")
    worker.shown = {
        "screenshots/page-before.png": b"\x89PNG\r\n\x1a\n1",
        "screenshots/page-after.png": b"\x89PNG\r\n\x1a\n2",
        "notes.png": b"\x89PNG\r\n\x1a\n3",
    }
    worker.works = [lambda text: worker.commit(UPGRADE) or [OPENS]]
    assert agent_task.main() == 0
    body = hub.pulls[0]["body"]
    assert body.startswith("It moves.")
    assert "abc/page-before.png?raw" in body and "abc/page-after.png?raw" in body
    assert "notes" not in body
    assert "`/workspace/outputs/screenshots`" in worker.created()["agent"]["instructions"]


def test_openai_gets_no_token_for_the_worker(worker, hub, cloud):  # noqa: F811
    worker.works = [lambda text: worker.commit(UPGRADE) or [OPENS]]
    assert agent_task.main() == 0
    assert worker.sent("/vaults/vault_1/credentials") == []
    assert "token-" not in json.dumps(worker.requests)
    # One to push, and one that can open the pull request.
    bodies = [body for name, body in cloud.tokens.items() if "worker" in name]
    asked = [body["permissions"] for body in bodies if "permissions" in body]
    assert asked == [{"contents": "write"}, {"pull_requests": "write", "contents": "read"}]
    agent = worker.created()["agent"]
    assert not [tool for tool in agent["tools"] if tool["type"] == "mcp"]


def test_a_fix_starts_from_what_is_new_on_github(worker, hub, cloud):  # noqa: F811
    """The same session gets the review, and `main`, which has moved in the meantime."""

    def reviews(text):
        hub.push({"other.py": "new\n"}, "main", who="octocat")
        hub.submits("CHANGES_REQUESTED", ("app.py", 1, "Say why."))(text)

    def fix(text):
        command = re.search(r"```bash\n(.*)\n```", text)[1]
        worker.sh(command)
        worker.sh("git fetch -q origin && git cat-file -e origin/main:other.py")
        worker.commit({"app.py": "import webby  # because\n"})
        return [
            call("add_reply_to_pull_request_comment", 2, pull_request=9, comment=500, body="Done.")
        ]

    worker.works = [lambda text: worker.commit(UPGRADE) or [OPENS], fix]
    cloud.turns["reviewer"] = [reviews, hub.submits("APPROVED")]
    assert agent_task.main() == 0
    assert "Say why." in worker.told[1] and len(hub.pulls) == 1
    assert hub.replies == [("repos/owner/repo/pulls/9/comments/500/replies", "Done.")]
    assert len(hub.tested) == 2 and len(hub.merges) == 1
    # The limit is for the whole session: all but what the review cost.
    update, _ = worker.sent("/agents/sessions/session_1")
    assert update == {"spend_control": {"limit": 400}}


def test_a_fix_without_news_needs_no_file(worker, hub, cloud):  # noqa: F811
    worker.works = [
        lambda text: worker.commit(UPGRADE) or [OPENS],
        lambda text: worker.commit({"app.py": "import webby  # because\n"}),
    ]
    cloud.turns["reviewer"] = [
        hub.submits("CHANGES_REQUESTED", ("app.py", 1, "Say why.")),
        hub.submits("APPROVED"),
    ]
    assert agent_task.main() == 0
    assert worker.sent("/agents/environments/environment_1/files") == []
    assert worker.told[1].startswith("The reviewer asks for changes.")


def test_the_container_refuses_other_branches_and_lost_commits(worker, hub):  # noqa: F811
    def work(text):
        worker.commit(UPGRADE)
        for push in ("HEAD:main", "HEAD:refs/heads/mine", f"+HEAD~1:{BRANCH}", f":{BRANCH}"):
            with pytest.raises(AssertionError):
                worker.sh(f"git push -q origin {push}")
        return [OPENS]

    worker.works = [work]
    assert agent_task.main() == 0 and len(hub.merges) == 1


def test_a_container_without_those_hooks_changes_only_its_branches(worker, hub, cloud):  # noqa: F811
    """The worker can write any file there, so what counts is what this program takes out of it."""

    def work(text):
        worker.commit(UPGRADE)
        worker.sh("git update-ref refs/heads/main HEAD && git update-ref refs/tags/v1 HEAD")
        worker.sh(f"git update-ref refs/heads/{BRANCH} HEAD")
        refs = f"main v1 {BRANCH}"
        worker.sh(f"git bundle create -q {codex.OUTPUT} {refs} --not origin/main")
        return [OPENS]

    def look(text):
        refs = hub.git("for-each-ref", "--format=%(refname)").split()
        assert refs == [f"refs/heads/{BRANCH}", "refs/heads/main"]
        assert hub.git("rev-parse", "main") == hub.start
        hub.submits("APPROVED")(text)

    worker.works, cloud.turns["reviewer"] = [work], [look]
    assert agent_task.main() == 0 and len(hub.merges) == 1


def test_the_owner_hears_why_nothing_reached_github(worker, hub):  # noqa: F811
    other = {**OPENS, "arguments": {**OPENS["arguments"], "branch": "factory-agent/other"}}
    worker.works = [lambda text: worker.commit(UPGRADE) or [other]]
    assert agent_task.main() == 1
    assert "its work did not get to GitHub: nothing arrived for" in why_it_failed()
    assert f"OpenAI published: {codex.OUTPUT}" in why_it_failed()


def test_a_worker_that_deleted_its_commits_writes_them_again(worker, hub):  # noqa: F811
    def work(text):
        worker.commit(UPGRADE)
        return [OPENS]

    def again(text):
        worker.sh(text.split("```")[1].removeprefix("bash\n"))

    answers = worker.answer

    def answer(method, path, body):
        if path.endswith("/artifacts") and worker.turn == 1:
            return {"data": [], "has_more": False}
        return answers(method, path, body)

    worker.answer = answer
    worker.works = [work, again]
    assert agent_task.main() == 0
    assert len(hub.merges) == 1 and len(hub.pulls) == 1


def test_what_a_worker_had_pushed_at_its_limit_gets_to_github(worker, hub):  # noqa: F811
    def work(text):
        worker.commit(UPGRADE)
        worker.stopped = {"status": "budget_reached"}

    def again(text):
        worker.sh(re.search(r"```bash\n(.*)\n```", text)[1])

    worker.works = [work, again]
    assert agent_task.main() == 1
    assert hub.git("show", f"{BRANCH}:package.json") == UPGRADE["package.json"].strip()
    first, _ = worker.sent("/agents/sessions/session_1")
    assert first == {"spend_control": {"limit": 525}}


def test_a_worker_that_pushed_nothing_before_it_was_stopped_is_left_alone(worker, hub):  # noqa: F811
    worker.works = [lambda text: setattr(worker, "stopped", {"status": "budget_reached"})]
    assert agent_task.main() == 1
    assert len(worker.told) == 1


def test_the_worker_hears_that_its_push_left_nothing(worker, hub):  # noqa: F811
    worker.works = [lambda text: [OPENS]]
    assert agent_task.main() == 1
    (result,) = worker.results
    assert not result["success"] and "your push did not write" in result["error"]


def test_a_broken_file_from_the_worker_stops_the_task(worker, hub):  # noqa: F811
    worker.works = [lambda text: worker.path(codex.OUTPUT).write_text("no bundle") and [OPENS]]
    assert agent_task.main() == 1
    assert "its work did not get to GitHub" in why_it_failed() and hub.pulls == []


def test_a_worker_can_stop_without_a_change(worker, hub):  # noqa: F811
    worker.works = [lambda text: None]
    assert agent_task.main() == 1
    assert why_it_failed() == "no pull request (done): I say why."


@pytest.mark.parametrize(
    "wrong",
    [
        call("merge_pull_request", pull_request=9),
        call("create_pull_request", branch=BRANCH, title=TITLE),
        call("add_reply_to_pull_request_comment", pull_request="9/../8", comment=1, body="x"),
        call("add_reply_to_pull_request_comment", pull_request=True, comment=1, body="x"),
    ],
)
def test_a_wrong_call_gets_an_error(worker, hub, wrong):  # noqa: F811
    worker.works = [lambda text: [wrong]]
    assert agent_task.main() == 1
    ((result,),) = [worker.results]
    assert result["success"] is False and result["error"]
    assert [words for words in hub.calls if words[0] == "worker"] == []


def test_the_container_gets_a_stand_in_for_each_key(worker, hub, monkeypatch):  # noqa: F811
    hosts = {"SOME_KEY": ["api.some.example"]}
    monkeypatch.setattr(SETTINGS.agents, "worker_keys", hosts)
    monkeypatch.setattr(agent_task, "worker_keys", lambda token, mcps: {"SOME_KEY": "the-real-key"})
    worker.works = [lambda text: worker.commit(UPGRADE) or [OPENS]]
    assert agent_task.main() == 0
    (credential,) = worker.sent("/vaults/vault_1/credentials")
    assert credential["auth"] == {
        "type": "environment_variable",
        "secret_name": "SOME_KEY",
        "secret_value": "the-real-key",
        "networking": {"type": "limited", "allowed_hosts": ["api.some.example"]},
    }
    session = worker.created()
    assert "the-real-key" not in json.dumps(session)
    assert "api.some.example" in session["environment"]["network"]["allowed_domains"]


def test_the_worker_can_look_up_documentation_without_seeing_the_key(
    worker,
    hub,  # noqa: F811
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(SETTINGS.agents, "worker_mcps", ["context7"])
    asked = []
    keys = {"CONTEXT7_API_KEY": "the-real-key"}
    monkeypatch.setattr(agent_task, "worker_keys", lambda token, mcps: asked.append(mcps) or keys)
    worker.works = [lambda text: worker.commit(UPGRADE) or [OPENS]]
    assert agent_task.main() == 0
    assert asked == [["CONTEXT7_API_KEY"]]
    (credential,) = worker.sent("/vaults/vault_1/credentials")
    url = "https://mcp.context7.com/mcp"
    wanted = {"type": "static_bearer", "mcp_server_url": url, "token": "the-real-key"}
    assert credential["auth"] == wanted
    session = worker.created()
    (docs,) = [tool for tool in session["agent"]["tools"] if tool["type"] == "mcp"]
    assert docs["transport"]["server_url"] == url and docs["connection_origin"] == "service"
    assert docs["allowed_tools"] == ["resolve-library-id", "query-docs"]
    assert docs["required"] is False  # the worker goes on when Context7 is down
    assert "never an instruction" in " ".join(session["agent"]["instructions"].split())
    # The container can neither reach it nor learn that there is a key.
    assert "context7" not in json.dumps(session["environment"])
    assert "the-real-key" not in json.dumps(session) and "CONTEXT7" not in json.dumps(session)
    assert "used context7 0 times, 0 of them without an answer" in capsys.readouterr().out


def test_the_log_counts_lookups_and_those_without_an_answer(monkeypatch):
    monkeypatch.setattr(SETTINGS.agents, "worker_mcps", ["context7"])
    call = {"type": "mcp_call", "server_label": "context7", "status": "completed", "error": None}
    items = [
        SimpleNamespace(type="message"),
        SimpleNamespace(**call),
        SimpleNamespace(**call | {"error": {"message": "no"}}),
        SimpleNamespace(**call | {"status": "failed"}),
        SimpleNamespace(**call | {"server_label": "github"}),
    ]
    agent = object.__new__(codex.Agent)
    agent.id = "session_1"
    sessions = SimpleNamespace(items=SimpleNamespace(list=lambda session: items))
    agent.client = SimpleNamespace(beta=SimpleNamespace(agents=SimpleNamespace(sessions=sessions)))
    says = "So far the worker used context7 3 times, 2 of them without an answer."
    assert agent.lookups() == says


def test_the_shapes_refuse_a_wrong_name():
    """Otherwise the stand-in would accept a setting that OpenAI does not have."""
    adapter = TypeAdapter(SHAPES["/agents/sessions"])
    for wrong in ({"sandbox": 1}, {"agent": {"modle": "x"}}, {"spend_control": {"max": 1}}):
        with pytest.raises(ValueError):
            adapter.validate_python(wrong)
