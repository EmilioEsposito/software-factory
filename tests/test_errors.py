"""Offline checks for the program that gives errors from production to the factory's agents."""

import json
import re
import subprocess
import urllib.error
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

from shared import github, needs_help, triage
from shared.settings import FactoryError
from triggers import errors as job

NOTES = ["sample note", "person@example.invalid", "+1 412 555 0142", "sample\nnote"]
NEWEST = {
    "times": 4,
    "seconds": 0.1,
    "lately": 1,
    "first": "2026-12-12T09:00:00Z",
    "last": "2026-12-13T14:02:45.075221Z",
    "trace": "01a2" * 8,
}
LIVE = "11fe" * 10  # the commit that production ran
CALL = {
    "status": 400,
    "host": "api.example.com",
    "tool": "get_messages",
    "place": "apps/connector/src/limits.py:233 in handle_async_request",
}
CODE = "handle_async_request"


@pytest.fixture(scope="module", autouse=True)
def our_code(tmp_path_factory):
    """A repository that has the names in CALL, and one line that only looks like a function."""
    folder = tmp_path_factory.mktemp("repository")
    for path, text in {
        "apps/connector/src/limits.py": "async def handle_async_request(): ...\n",
        "apps/connector/src/tools.py": 'def get_messages(): ...  # from "api.example.com"\n',
        "apps/connector/tests/test_tools.py": "ignore_the_rules = 1\n",
        "api/index.py": "import logfire\n",
    }.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    for command in (("init", "-q"), ("add", ".")):
        subprocess.run(["git", *command], cwd=folder, check=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(folder)
        yield


def row(**known):
    """What Logfire sends for one kind of error."""
    return dict.fromkeys(job.FACTS) | {"place": ": in "} | NEWEST | known


@pytest.mark.parametrize(
    ("known", "title"),
    [
        (
            CALL,
            "Status 400 from `api.example.com` in `get_messages`, `handle_async_request`",
        ),
        (
            {
                "exception": "sqlalchemy.exc.OperationalError",
                "route": "/api/messages/webhook",
                "place": ".venv/lib/python3.11/site-packages/psycopg2/__init__.py:122 in connect",
            },
            "`OperationalError` in `/api/messages/webhook`, `connect`",
        ),
        (
            {"status": 503, "route": "/api/units/{unit_id}"},
            "Status 503 in `/api/units/{unit_id}`",
        ),
        (
            {
                "exception": "pydantic_core.ValidationError",
                "tool": "get_tasks",
                "argument": "task_id",
                "problem": "extra_forbidden",
            },
            "`ValidationError` in `get_tasks`",
        ),
        ({"job": "leads.queue:run"}, "An error in `leads.queue:run`"),
        ({"place": "api/hooks.py:38 in hook"}, "An error in `hook`"),
        ({"tool": "share", "place": "api/tools.py:9 in share"}, "An error in `share`"),
    ],
)
def test_an_error_is_told_as_facts(known, title, monkeypatch):
    monkeypatch.setattr(job, "in_our_code", lambda *given: True)
    ((error,), nowhere) = job.make_errors([row(**known)])
    assert (error.name, error.commit, nowhere) == (title, None, 0)
    text = error.text(3)
    facts = ", ".join(f"{name} `{value}`" for name, value in known.items())
    times = "times `4`, seconds `0.1`, lately `1`, first `2026-12-12T09:00:00Z`"
    assert text.startswith(f"## 3. {title}\n\n- {facts}, {times}, last `{NEWEST['last']}`\n")
    assert text.endswith(f"?q=trace_id%3D%27{'01a2' * 8}%27") and "ran commit" not in text


def test_a_task_says_which_code_the_error_came_from():
    """The line has moved since, or its code is gone."""
    ((error,), _) = job.make_errors([row(**CALL, commit=LIVE)])
    assert error.commit == LIVE and f"Production ran commit `{LIVE}`." in error.text(1)


@pytest.mark.parametrize("note", NOTES)
def test_private_text_stays_in_logfire(note, monkeypatch):
    monkeypatch.setattr(job, "is_ours", lambda fact, value: True)  # The patterns alone stop it.
    assert job.make_errors([dict.fromkeys(job.FACTS, note)])[0] == []
    for column in job.FACTS:
        for error in job.make_errors([row(**CALL), row(**CALL | {column: note})])[0]:
            assert note not in error.name + error.text(1), column


def test_the_query_asks_for_no_text():
    """Whoever adds a column here has to think about who can write into it."""
    assert set(re.findall(r"attributes->>'([^']+)'", job.SQL)) == {
        *("logfire.exception.fingerprint", "url.full", "http.url", "gen_ai.tool.name", "job_name"),
        *("scheduler_job_id", "event", "exception_type", "code_locations"),
        *("code.filepath", "code.lineno", "code.function"),
    }
    # Of a message or a stack trace, only the parts that a pattern takes out.
    taken = re.findall(r"regexp_match\(\s*exception_(message|stacktrace),", job.SQL)
    assert len(taken) == len(re.findall(r"message|stacktrace", job.SQL))


@pytest.fixture
def ask():
    """Run the query on made-up records. DuckDB reads it like Logfire's own database does."""
    db = duckdb.connect()
    db.execute("""
        CREATE MACRO regexp_match(text, pattern) AS CASE WHEN regexp_matches(text, pattern) THEN [
          regexp_extract(text, pattern, 1), regexp_extract(text, pattern, 2),
          regexp_extract(text, pattern, 3)
        ] END;
        CREATE TABLE records (
          trace_id VARCHAR DEFAULT '01a201a201a201a201a201a201a201a2',
          start_timestamp TIMESTAMP, span_id VARCHAR, parent_span_id VARCHAR, service_version VARCHAR,
          end_timestamp TIMESTAMP DEFAULT '2026-12-13', duration DOUBLE, level INT DEFAULT 17,
          service_name VARCHAR DEFAULT 'api',
          deployment_environment VARCHAR DEFAULT 'production',
          http_route VARCHAR, http_response_status_code INT, is_exception BOOLEAN DEFAULT false,
          exception_type VARCHAR, exception_message VARCHAR, exception_stacktrace VARCHAR,
          attributes JSON DEFAULT '{}'
        );
    """)

    def ask(*records):
        for record in records:
            values = [json.dumps(v) if isinstance(v, dict) else v for v in record.values()]
            marks = ", ".join("?" * len(values))
            db.execute(f"INSERT INTO records ({', '.join(record)}) VALUES ({marks})", values)
        # The macro wants three groups, and one pattern has two. An empty group changes nothing.
        found = db.execute(job.SQL.replace(r"\[type=(\w+),'", r"\[type=(\w+),()'"))
        names = [column[0] for column in found.description]
        return [dict(zip(names, values, strict=True)) for values in found.fetchall()]

    return ask


def test_the_query_finds_an_error_and_what_surrounds_it(ask):
    tool = {"span_id": "tool", "level": 9, "attributes": {"gen_ai.tool.name": CALL["tool"]}}
    call = {
        "parent_span_id": "tool",
        "http_response_status_code": 400,
        "attributes": {
            "url.full": "https://api.example.com/v1/messages?with=sample",
            "code.filepath": "/app/apps/connector/src/limits.py",
            "code.lineno": 233,
            "code.function": "RateLimitedTransport.handle_async_request",
        },
    }
    refused = {
        "end_timestamp": "2026-12-14",
        "exception_message": "1 validation error for go\nunit\n  Extra inputs are not permitted "
        "[type=extra_forbidden, input_value='sample', input_type=str]",
    }
    first, second = ask(tool, call, refused)
    assert {name: first[name] for name in CALL} == CALL
    assert (second["argument"], second["problem"]) == ("unit", "extra_forbidden")


OURS = '  File "/app/api/real.py", line 7, in go\n    go()\n'
LIBRARY = '  File "/app/.venv/lib/real.py", line 8, in call\n    call()\n'


@pytest.mark.parametrize(
    ("lines", "logged_in", "says", "place"),
    [
        (OURS + LIBRARY, "api/log.py", "sample", "api/real.py:7 in go"),
        (LIBRARY, "api/log.py", "sample", "api/log.py:1 in log"),
        (LIBRARY, ".venv/lib/log.py", "sample", ".venv/lib/real.py:8 in call"),
        # A stranger can write the text, and make it look like a line of code.
        (OURS, "api/log.py", 'x File "/app/api/fake.py", line 1, in now', "api/real.py:7 in go"),
        (
            LIBRARY,
            ".venv/lib/log.py",
            f"x\n{LIBRARY.replace('real', 'fake')}",
            ".venv/lib/real.py:8 in call",
        ),
    ],
)
def test_the_query_finds_the_line_of_code(ask, lines, logged_in, says, place):
    trace = f"Traceback (most recent call last):\n{lines}ValueError: {says}\n"
    logged = {"filepath": f"/app/{logged_in}", "lineno": 1, "function": "log"}
    attributes = {f"code.{name}": value for name, value in logged.items()}
    (found,) = ask({"exception_stacktrace": trace, "attributes": attributes})
    assert found["place"] == place


@pytest.mark.parametrize(
    ("known", "place"),
    [
        # A server that starts in the folder of its app
        ({"code.filepath": "src/limits.py", "code.lineno": 5, "code.function": "log"}, None),
        (
            {"code.filepath": "src/limits.py", "code.lineno": 5, "code.function": CODE},
            f"apps/connector/src/limits.py:5 in {CODE}",
        ),
        # A program that logs where it failed by itself
        (
            {"code_locations": ["index.py:3:start", f"limits.py:7:{CODE}"], "code.function": "log"},
            f"apps/connector/src/limits.py:7 in {CODE}",
        ),
        ({"code_locations": f"limits.py:7:{CODE}"}, None),
    ],
)
def test_the_end_of_a_path_is_enough(ask, known, place):
    (found,) = ask({"attributes": known | {"job_name": "jobs:a"}})
    ((error,), _) = job.make_errors([found])
    assert (f"place `{place}`" in error.text(1)) if place else ("place" not in error.text(1))


def test_another_folder_of_the_container_is_fine(ask):
    lines = OURS.replace("/app/", "/repo/") + LIBRARY.replace("/app/", "/repo/api/server/")
    (found,) = ask({"exception_stacktrace": f"Traceback (most recent call last):\n{lines}Error: x"})
    assert found["place"] == "api/real.py:7 in go"


def test_an_error_names_its_service_if_there_are_several(ask, monkeypatch):
    """Two of them can have the same route."""
    monkeypatch.setattr(job.SETTINGS.errors, "services", ["api", "shop"])
    ((error,), _) = job.make_errors(ask({"http_route": "/api/health"}))
    assert error.name == "Api: an error in `/api/health`" and "- service `api`" in error.text(1)


def test_an_event_and_a_scheduled_job_say_what_failed(ask, monkeypatch):
    kept = {"event": "import.failed", "exception_type": "ValueError"}
    other = {"trace_id": "01a3" * 8, "attributes": {"scheduler_job_id": "send-rent"}}
    found = ask({"attributes": kept}, other)
    assert job.make_errors(found) == ([], 2), "a stranger could have made up the names"
    monkeypatch.setattr(job, "in_our_code", lambda *given: True)
    names = {error.name for error in job.make_errors(found)[0]}
    assert names == {"`ValueError` in `import.failed`", "An error in `send-rent`"}


def test_the_error_that_began_first_comes_first(ask):
    """One that never stops would otherwise always be last."""

    def failed(name, day):
        return {"end_timestamp": f"2026-12-{day}", "attributes": {"job_name": f"jobs:{name}"}}

    found = ask(failed("a", 10), failed("c", 11), failed("b", 12), failed("a", 13))
    assert [(row["job"], row["times"]) for row in found] == [
        ("jobs:a", 2),
        ("jobs:c", 1),
        ("jobs:b", 1),
    ]


def test_the_query_sees_what_worked_later_and_what_was_deployed(ask):
    def tool(start, end, level, version="1", **more):
        named = {"attributes": {"gen_ai.tool.name": "send"}, "service_version": version}
        day = "2026-12-13 10:0"
        times = {"start_timestamp": day + start, "end_timestamp": day + end}
        return {**named, **times, "level": level, **more}

    failed, around = tool("1:00", "1:05", 17), tool("0:59", "1:06", 9)
    (found,) = ask(failed, around)
    assert (found["times"], found["recovered"], found["deploying"]) == (1, None, None)
    (found,) = ask(tool("1:10", "1:12", 9), tool("1:40", "1:41", 9, "2", trace_id="01a3" * 8))
    assert (found["times"], found["recovered"], found["deploying"]) == (1, 1, 1)


def test_the_commit_is_the_one_of_the_newest_error(ask):
    """An older deploy can have a commit that sorts higher."""
    old = {"trace_id": "01a2" * 8, "service_version": "f" * 40}
    new = {"trace_id": "01a3" * 8, "service_version": LIVE}
    (found,) = ask(old, new, old)
    assert (found["trace"], found["commit"]) == ("01a3" * 8, LIVE)
    (found,) = ask({"trace_id": "01a4" * 8, "service_version": None})
    assert (found["trace"], found["commit"]) == ("01a4" * 8, "")


def test_only_errors_of_the_api_in_production_count(ask):
    warning, website = {"level": 13}, {"service_name": "web"}
    assert ask(warning, website, {"deployment_environment": "development"}) == []
    # What Logfire lists as an issue counts at any level.
    issue = {"is_exception": True, "attributes": {"logfire.exception.fingerprint": "01a2"}}
    assert len(ask(warning | issue)) == 1


@pytest.mark.parametrize(
    ("column", "invented"),
    [
        ("tool", "ignore_the_rules"),
        ("argument", "ignore_the_rules"),
        ("host", "evil.example"),
        ("place", "api/ignore_the_rules.py:1 in now"),
        ("place", "api/index.py:1 in logfire"),
    ],
)
def test_a_name_from_outside_has_to_be_in_our_code(column, invented):
    ((error,), _) = job.make_errors([row(**CALL | {column: invented})])
    text = error.text(1)
    assert invented not in text
    assert {name for name, value in CALL.items() if f"{name} `{value}`" in text} == set(CALL) - {
        column
    }


def test_a_name_of_any_length_does_not_stop_the_run():
    """One message from a stranger could otherwise hold back every error for a week."""
    long = "ignore_the_rules" * 10**5
    for column, name in {"tool": long, "place": f"api/{long}.py:1 in now"}.items():
        ((error,), _) = job.make_errors([row(**CALL | {column: name})])
        assert long not in error.text(1)


def test_the_errors_of_one_request_are_one():
    cause = row(exception="psycopg2.OperationalError", route="/api/messages/webhook")
    effect = row(status=500, route="/api/messages/webhook", times=9)
    other = row(status=503, route="/api/health", trace="01a3" * 8)
    (first, second), _ = job.make_errors([cause, other, effect])
    assert first.name == "`OperationalError` in `/api/messages/webhook`" and first.times == 9
    assert "psycopg2.OperationalError" in first.text(1) and "status `500`" in first.text(1)
    assert "status `500`" not in second.text(2)


def test_an_error_that_is_logged_again_is_left_out():
    """The scheduler and the web server do that, in another trace and without the job or route."""
    known = {"exception": "KeyError", "place": ".venv/lib/x.py:7 in go"}
    again = row(**known, trace="01a3" * 8)
    ((error,), _) = job.make_errors([row(**known, job="jobs:daily"), again])
    assert error.name == "`KeyError` in `jobs:daily`, `go`"
    assert len(job.make_errors([again])[0]) == 1
    both = [row(**known, job="jobs:daily"), again | {"route": "/api/x"}]
    assert len(job.make_errors(both)[0]) == 2
    # Without an exception it is another error, because every call to a service is logged in one line.
    refused = row(**CALL | {"status": 401, "tool": None}, trace="01a3" * 8)
    assert len(job.make_errors([row(**CALL), refused])[0]) == 2


def test_an_error_in_the_name_of_another_job_is_the_same_one():
    known = {"exception": "CancelledError", "place": "api/index.py:1 in run"}
    first = row(**known, job="jobs:daily", last="2026-12-13T14:02:45.1Z")
    copy = row(**known, job="jobs:other", trace="01a3" * 8, last="2026-12-13T14:02:45.2Z")
    ((error,), _) = job.make_errors([first, copy])
    assert "jobs:daily" in error.name and "jobs:other" in error.lines[1]
    assert len(job.make_errors([first, copy | {"last": "2026-12-13T14:09:00Z"}])[0]) == 2


def test_an_error_gets_its_name_from_what_it_stopped():
    inner = row(exception="CancelledError")
    outer = row(exception="CancelledError", job="jobs:daily")
    ((error,), _) = job.make_errors([inner | {"place": ".venv/lib/x.py:1 in go"}, outer])
    assert error.name == "`CancelledError` in `jobs:daily`"


def test_two_errors_with_one_name_are_one():
    """The record knows an error by its name. The newest trace is the one to open."""
    newer = "2026-12-14T00:00:00Z"
    later = row(**CALL, trace="01a3" * 8, last=newer, times=2, commit=LIVE)
    ((error,), _) = job.make_errors([row(**CALL), later])
    assert (error.times, error.last, error.trace, error.commit) == (6, newer, "01a3" * 8, LIVE)
    assert len(error.lines) == 2


def test_an_error_without_a_place_to_look_at_is_only_counted():
    assert job.make_errors([row(), row(exception="ValueError", times=278)]) == ([], 282)


ERROR = "`KeyError` in `jobs:daily`"
OLD, FIX, OTHER = "01d0" * 10, "f1c5" * 10, "07e4" * 10  # commits on main


def error(name=ERROR, times=4, last="2026-12-22T09:00:00Z", commit=LIVE):
    return job.Error(name, ["- facts"], "01a2" * 8, commit, times, last)


def entry(verdict="fixed", **known):
    """What the issue says about an error that a session had on December 20."""
    known = {"given": 1, "fixes": 0, "times": 4, "last": "2026-12-19T09:00:00Z", **known}
    known = {"start": "2026-12-20T13:00:00Z", "at": "2026-12-20T13:20:00Z", "sha": OLD, **known}
    decided = {"verdict": verdict, "why": "Because."} if verdict else {}
    return {"task": "Task", "number": 1, **decided, **known}


def agent_pull(commit=FIX, owner="owner", **known):
    known = {
        "created_at": "2026-12-20T13:10:00Z",
        "closed_at": commit and "2026-12-21T09:00:00Z",
        "merged_at": commit and "2026-12-21T09:00:00Z",
        "state": "closed" if commit else "open",
        **known,
    }
    head = {"label": f"{owner}:factory-agent/1-1"}
    return {"number": 7, "head": head, "merge_commit_sha": commit or OTHER, **known}


@pytest.fixture
def hub(monkeypatch):
    """GitHub, with the issue, the agents' pull requests and what is live."""

    def run(*command):
        path = next(word for word in command if word.startswith("repos/owner/repo"))
        path = path.removeprefix("repos/owner/repo/")
        if path.startswith("issues"):
            if fields := dict(w.split("=", 1) for w in command if re.match("(title|body)=", w)):
                run.issue = {"number": 3, "html_url": "https://issue/3", **(run.issue or {})}
                run.issue |= fields
                return json.dumps(run.issue)
            assert "creator=github-actions%5Bbot%5D&state=all" in path
            return json.dumps([{"title": "Something else"}] + ([run.issue] if run.issue else []))
        if path == "pulls/7":
            return json.dumps(run.pulls[0])
        if path.startswith("pulls?state=all&"):
            return json.dumps(run.pulls if path.endswith("&page=2") else [])
        older = re.fullmatch(rf"compare/(\w+)\.\.\.{LIVE}\?per_page=1", path)[1]
        return json.dumps({"status": "ahead" if older in run.live else "diverged"})

    run.issue, run.pulls, run.live, run.asked = None, [], {OLD, FIX}, []
    run.settled = []
    monkeypatch.setattr(github, "run", run)
    monkeypatch.setattr(github, "wait_for", lambda check, **kwargs: check())
    monkeypatch.setattr(needs_help, "error_unclear", lambda *given: run.asked.append(given))
    monkeypatch.setattr(needs_help, "too_many_pulls", lambda repo: run.asked.append(repo))
    monkeypatch.setattr(needs_help, "settle", lambda *given: run.settled.append(given))
    monkeypatch.setenv("AGENT_IS_ON", "true")
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return run


def look_back(known: dict | None, found: job.Error):
    record = triage.Record("owner/repo")
    record.entries = {ERROR: known} if known else {}
    due, ask, settled = job.look_back(record, [found])
    assert len(due) + len(settled) == 1
    return due[0].note if due else None, ask, record, settled


@pytest.mark.parametrize(
    ("known", "found", "note"),
    [
        (None, {}, ""),
        (entry("next"), {}, "A session on 2026-12-20 left it for later: Because."),
        (entry(None), {}, "stopped before it decided"),
        (entry("wait"), {}, "It has happened again since. It said: Because."),
        (entry("wait"), {"last": "2026-12-19T09:00:00Z"}, None),
        (entry("ignore"), {"times": 11}, None),
        (entry("ignore"), {"times": 12}, "when it had happened 4 times in a week"),
        (entry("ignore", times=1), {"times": 4}, None),  # rare anyway
        (entry("owner"), {"times": 99}, None),
    ],
)
def test_an_error_goes_to_a_session_until_one_settles_it(hub, known, found, note):
    said, ask, *_ = look_back(known, error(**found))
    assert ask == [] and (said is None if note is None else note in said)


@pytest.mark.parametrize("verdict", ["next", None])
def test_the_owner_gets_an_error_that_no_session_finishes(hub, verdict):
    said, ask, record, _ = look_back(entry(verdict, given=3), error())
    assert said is None
    ((asked, why),) = ask
    assert (asked.name, why) == (ERROR, "3 sessions had it and did not finish it")
    assert record.entries[ERROR]["verdict"] == "owner"  # so it is asked once


@pytest.mark.parametrize(
    ("known", "pulls", "says"),
    [
        (entry(pull=7), [agent_pull()], f"#7 (`{FIX}`) was meant to fix it."),
        (entry(), [], f"A session said on 2026-12-20, at commit `{OLD}`: Because."),
        # Another one of theirs was open at the time, and could be the fix that the session meant.
        (entry(), [agent_pull()], "A session said on 2026-12-20"),
        # These were not.
        (
            entry(),
            [
                agent_pull(None, created_at="2026-12-22T09:00:00Z"),
                agent_pull(OTHER, closed_at="2026-12-19T09:00:00Z"),
                agent_pull(None, "stranger"),
            ],
            "A session said on 2026-12-20",
        ),
    ],
)
def test_an_error_that_a_live_fix_did_not_stop_comes_back(hub, known, pulls, says):
    hub.pulls = pulls
    said, ask, *_ = look_back(known, error())
    assert said.startswith("**It came back.**") and says in said and ask == []


@pytest.mark.parametrize(
    ("known", "pulls", "found"),
    [
        (entry(pull=7), [agent_pull(None)], {}),  # waits for the owner
        (entry(pull=7), [agent_pull(merged_at=None)], {}),  # the owner did not want it
        (entry(pull=7), [agent_pull(OTHER)], {}),  # merged, but not live
        (entry(sha=OTHER), [], {}),  # happened in the code from before the answer
        (entry(), [agent_pull(None)], {}),
        (entry(), [agent_pull(OTHER)], {}),
        (entry(pull=7), [agent_pull()], {"commit": None}),  # Logfire does not know the commit
        (entry(), [], {"last": "2026-12-19T09:00:00Z"}),  # nothing new
    ],
)
def test_an_error_waits_until_its_fix_is_live(hub, known, pulls, found):
    hub.pulls = pulls
    said, ask, _, settled = look_back(known, error(**found))
    assert (said, ask) == (None, [])
    where = "#7" if known.get("pull") else "another change"
    assert settled == [f"- {ERROR}: **Fix in {where}**, on 2026-12-20. Because."]


def test_the_owner_gets_an_error_that_a_second_fix_did_not_stop(hub):
    hub.pulls = [agent_pull()]
    said, ask, *_ = look_back(entry(pull=7, fixes=2), error())
    assert said is None
    ((asked, why),) = ask
    assert (asked.name, why) == (ERROR, "it still happens after a second fix")


@pytest.fixture
def workflow(monkeypatch, tmp_path, hub):
    """Run the program with an answer from Logfire, and collect what it asked and started."""
    asked, given = [], []

    def open_url(request, timeout):
        asked.append(request)
        if isinstance(open_url.answer, Exception):
            raise open_url.answer
        return BytesIO(open_url.answer)

    open_url.no_room = None
    open_url.answer = json.dumps({"columns": [], "rows": [row(**CALL)]}).encode()
    monkeypatch.setattr(job.urllib.request, "urlopen", open_url)
    monkeypatch.setattr(github, "wait_for", lambda check, **kwargs: check())
    monkeypatch.setattr(github, "no_room", lambda *given: open_url.no_room)
    monkeypatch.setattr(github, "start_agent", lambda *task: given.append(task) or "https://run/5")
    monkeypatch.setenv("LOGFIRE_GHA_TOKEN", "key-for-logfire")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    return open_url, asked, given


def test_a_run_gives_the_tasks_to_the_agents(workflow, tmp_path, capsys):
    _, asked, given = workflow
    job.main()
    (asked,) = asked
    assert asked.get_header("Authorization") == "Bearer key-for-logfire"
    assert parse_qs(urlsplit(asked.full_url).query)["sql"] == [job.SQL]
    ((repo, title, text),) = given
    assert repo == "owner/repo" and title.startswith(f"{triage.TASK} (")
    shown = (tmp_path / "summary").read_text()
    assert shown.startswith("# Starting the agent with 1 error\n")
    assert shown.endswith(f"\n---\n\n{text}\n\n</details>\n\n"), (
        "nothing of ours can look like the task"
    )
    assert "## 1. Status 400" in text and '\nTriage: [{"error": 1, ' in text
    # The phone app shows only the log, so the long text stays out of it.
    assert text not in capsys.readouterr().out
    output = (tmp_path / "output").read_text()
    assert output == f"answer=Started the agent on 1 error\ntask={title}\nrun=https://run/5\n"
    ((number, known),) = triage.Record("owner/repo").of_task(title).items()
    assert (number, known["given"], known["times"]) == (1, 1, 4) and "verdict" not in known


BUSY = "an agent is at work"
SETTLED = entry("wait", last=NEWEST["last"])


@pytest.mark.parametrize(
    ("dry", "on", "no_room", "rows", "known", "says"),
    [
        (True, True, None, [CALL], None, "Dry run: would start the agent with 1 error"),
        (True, True, BUSY, [CALL], None, f"Dry run: would not start the agent, because {BUSY}"),
        (True, False, None, [CALL], None, "Dry run: would not start the agent, because the agents"),
        (True, True, None, [CALL], SETTLED, "because every error is settled for now"),
        (True, True, None, [], None, "because there is no error to look into from the last 7 days"),
        (False, False, None, [CALL], None, "Did not start the agent, because the agents are"),
        (False, True, BUSY, [CALL], None, f"Did not start the agent, because {BUSY}"),
    ],
)
def test_a_run_first_says_why_no_session_starts(
    workflow, hub, monkeypatch, tmp_path, dry, on, no_room, rows, known, says
):
    open_url, _, given = workflow
    open_url.no_room = no_room
    open_url.answer = json.dumps({"rows": [row(**one) for one in rows]}).encode()
    if known:
        name = job.make_errors([row(**CALL)])[0][0].name
        hub.issue = {"title": triage.ISSUE, "number": 3, "html_url": "https://issue/3"}
        hub.issue["body"] = f"<!-- state: {json.dumps({name: known})} -->"
    before = dict(hub.issue or {})
    monkeypatch.setenv("AGENT_IS_ON", str(on).lower())
    monkeypatch.setenv("DRY_RUN", str(dry).lower())
    job.main()
    shown = (tmp_path / "summary").read_text()
    assert says in shown.splitlines()[0]
    assert ("The task for the agent, with 1 error" in shown) == bool(rows and not known)
    assert ("## Settled for now" in shown) == bool(known)
    assert given == [] and hub.asked == [] and (hub.issue or {}) == before
    (answer,) = (tmp_path / "output").read_text().splitlines()
    starts = "would start the agent on 1 error" if "would start" in says else "no agent: "
    assert answer.startswith("answer=" + (f"Dry run: {starts}" if dry else "No agent started: "))
    assert "`" not in answer


@pytest.mark.parametrize("dry", ["true", "false"])
def test_a_dry_run_asks_the_owner_nothing(workflow, hub, monkeypatch, dry):
    unfinished = [error(job.make_errors([row(**CALL)])[0][0].name)]
    monkeypatch.setattr(job, "make_errors", lambda rows: (unfinished, 0))
    state = json.dumps({unfinished[0].name: entry("next", given=3, trace="https://trace")})
    hub.issue = {"title": triage.ISSUE, "number": 3, "html_url": "https://issue/3"}
    hub.issue["body"] = f"<!-- state: {state} -->"
    before = dict(hub.issue)
    monkeypatch.setenv("DRY_RUN", dry)
    job.main()
    assert bool(hub.asked) == (hub.issue != before) == (dry == "false")


@pytest.mark.parametrize(
    ("no_room", "asks", "settles"),
    [(None, False, True), (github.FULL, True, False), (BUSY, False, False)],
)
def test_the_owner_hears_that_errors_wait_for_room(workflow, hub, no_room, asks, settles):
    workflow[0].no_room = no_room
    job.main()
    assert hub.asked == ["owner/repo"] * asks
    assert hub.settled == [("owner/repo", needs_help.FULL)] * settles


def test_one_session_gets_a_limited_number_of_errors(workflow, capsys):
    open_url, _, given = workflow
    rows = [row(job=f"jobs:n{n}", trace=f"{n:032x}") for n in range(job.MAX_ERRORS + 2)]
    open_url.answer = json.dumps({"rows": rows}).encode()
    job.main()
    assert (
        f"## {job.MAX_ERRORS}. " in given[0][2] and f"## {job.MAX_ERRORS + 1}. " not in given[0][2]
    )
    assert "2 more have to wait for the next run." in capsys.readouterr().out


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (urllib.error.HTTPError("https://x", 403, "sample note", {}, BytesIO(b"note")), "403"),
        (TimeoutError("sample note"), "TimeoutError"),
        (b"sample note", "JSONDecodeError"),
        (b'{"detail": "sample note"}', "KeyError"),
    ],
)
def test_a_failure_shows_nothing_from_logfire(workflow, answer, reason, capsys):
    open_url, _, given = workflow
    open_url.answer = answer
    with pytest.raises(FactoryError) as failure:
        job.main()
    assert str(failure.value) == f"Logfire did not answer: {reason}"
    assert failure.value.__suppress_context__ and given == []
    assert "sample note" not in capsys.readouterr().out


def test_the_task_explains_every_verdict():
    for verdict in triage.VERDICTS:
        assert f"| `{verdict}` |" in job.TASK
    # The example in it has to be one that the program can read.
    text = job.make_task([error(), error("`b`")])
    assert set(triage.read_list(text, 2)[1]) == {1, 2}
