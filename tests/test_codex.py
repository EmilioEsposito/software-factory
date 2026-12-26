"""Offline checks for a reviewer on Codex, against a stand-in for OpenAI."""

import contextlib
import json
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from openai.auth import _workload
from openai.types.beta.agents import session_create_params
from openai.types.beta.agents.sessions import event_create_params
from openai.types.beta.agents.vaults import credential_create_params
from pydantic import TypeAdapter
from test_factory_agent import (  # noqa: F401 - the fixtures
    BRANCH,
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

import claude
import codex
import factory_agent
from settings import SETTINGS

SHAPES = {  # what OpenAI's own package says about each body
    "/agents/sessions": session_create_params.SessionCreateParamsNonStreaming,
    "/agents/sessions/session_1/events": event_create_params.EventCreateParams,
    "/vaults/vault_1/credentials": credential_create_params.CredentialCreateParams,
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


@pytest.fixture
def openai(monkeypatch, cloud, hub):  # noqa: F811
    """The worker runs on Claude and has done its part. The reviewer runs on Codex."""
    openai, exchanges = OpenAI(), []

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
            content = json.dumps(answer).encode()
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
    monkeypatch.setattr(SETTINGS.agents, "reviewer", "codex")
    openai.exchanges = exchanges
    openai.act = hub.submits("APPROVED")
    cloud.turns["worker"] = [hub.works(UPGRADE)]
    yield openai
    server.shutdown()
    server.server_close()


def test_a_reviewer_on_codex_can_approve_a_change(openai, hub, cloud, capsys):  # noqa: F811
    assert factory_agent.main() == 0
    assert len(hub.merges) == 1 and len(cloud.sent("/v1/sessions")) == 1
    (exchange, *_) = openai.exchanges
    assert exchange["subject_token"] == "who-i-am for https://api.openai.com/v1"
    assert (exchange["identity_provider_id"], exchange["service_account_id"]) == (
        "provider",
        "account",
    )
    assert "The reviewer stopped: done. Cost: $0.42" in capsys.readouterr().out
    # Nothing stays there: not the token, not the container, and not the code.
    gone = ["/vaults/vault_1", "/agents/sessions/session_1", "/files/file_1"]
    assert openai.deleted() == gone


def test_the_reviewer_can_do_as_little_as_on_claude(openai, hub, cloud):  # noqa: F811
    assert factory_agent.main() == 0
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
    assert factory_agent.main() == 0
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
    assert factory_agent.main() == 0
    why = why or "session_budget_exceeded"
    assert f"- the reviewer submitted no review ({why}): I say why.\n" in asked_owner(hub)


def test_a_session_without_a_turn_is_not_done(openai, hub):  # noqa: F811
    """Until its container is ready, a session is idle, as it is after its work."""
    openai.turns = [{}, {"status": "queued"}, {"status": "in_progress"}, {"status": "completed"}]
    assert factory_agent.main() == 0
    assert len(openai.turns) == 1 and len(hub.merges) == 1


def test_a_call_that_needs_a_person_is_refused(openai, hub):  # noqa: F811
    asks = {"type": "mcp_approval_request", "request_id": "one"}
    openai.looks = [{"status": "requires_action", "required_actions": [asks]}, {}]
    openai.turns = [{"status": "waiting"}, {"status": "completed"}]
    assert factory_agent.main() == 0
    ((answer,),) = [body["events"] for body in openai.sent("/agents/sessions/session_1/events")]
    assert (answer["request_id"], answer["response"]["decision"]) == ("one", "deny")


def test_a_reviewer_that_takes_too_long_is_stopped(openai, hub, monkeypatch):  # noqa: F811
    monkeypatch.setattr(codex, "MAX_MINUTES", 0)
    openai.act = lambda text: None
    assert factory_agent.main() == 0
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
    assert factory_agent.main() == 0
    assert f"The reviewer stopped: done. Cost: ${cost}" in capsys.readouterr().out


def test_an_unknown_cost_counts_as_all_that_was_allowed(openai, hub, cloud, capsys):  # noqa: F811
    """The worker then gets no more money, because the task could go over its limit."""
    openai.spend = {"consumed": None}
    openai.act = hub.submits("CHANGES_REQUESTED", ("app.py", 1, "No."))
    assert factory_agent.main() == 0
    assert "- this task has used up its $5, for the worker" in asked_owner(hub)
    assert "OpenAI does not say what the reviewer cost" in capsys.readouterr().out


def test_nothing_runs_without_a_limit(openai, hub):  # noqa: F811
    openai.spend = {"consumed": None, "limit": None}
    openai.act = lambda text: None
    assert factory_agent.main() == 0
    assert "- OpenAI did not accept the limit" in asked_owner(hub)
    assert "/agents/sessions/session_1" in openai.deleted()


@pytest.mark.parametrize("missing", codex.Agent.NEEDS)
def test_a_missing_variable_stops_the_task_first(openai, hub, cloud, monkeypatch, missing):  # noqa: F811
    monkeypatch.setenv(missing, "")
    assert factory_agent.main() == 1
    assert why_it_failed() == f"'codex' needs these from the repository on GitHub: {missing}"
    assert cloud.sent("/v1/sessions") == [], "before the worker costs anything"


@pytest.mark.parametrize(
    ("setting", "model"), [("codex", "gpt-6.3-astra"), ("codex/gpt-6.2-sol", "gpt-6.2-sol")]
)
def test_the_settings_can_name_the_model(openai, hub, monkeypatch, setting, model):  # noqa: F811
    monkeypatch.setattr(SETTINGS.agents, "reviewer", setting)
    assert factory_agent.main() == 0
    assert openai.created()["agent"]["model"] == model


def test_codex_cannot_be_the_worker_yet(openai, hub, cloud, monkeypatch):  # noqa: F811
    monkeypatch.setattr(SETTINGS.agents, "worker", "codex")
    assert factory_agent.main() == 1
    assert why_it_failed() == "'codex' cannot run the worker yet, only the reviewer"
    assert cloud.sent("/v1/sessions") == []


def test_the_shapes_refuse_a_wrong_name():
    """Otherwise the stand-in would accept a setting that OpenAI does not have."""
    adapter = TypeAdapter(SHAPES["/agents/sessions"])
    for wrong in ({"sandbox": 1}, {"agent": {"modle": "x"}}, {"spend_control": {"max": 1}}):
        with pytest.raises(ValueError):
            adapter.validate_python(wrong)
