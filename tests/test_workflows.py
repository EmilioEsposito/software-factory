"""Offline checks for the shared workflows, and for the files in `example` that call them."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from dark_factory import update_dependencies
from light_factory import agent_task
from light_factory.platforms import claude_gha
from shared import github, lockfiles, needs_help
from shared.settings import SETTINGS
from triggers import errors_follow, issues

WORKFLOWS = Path(__file__).parents[1] / ".github/workflows"
SOURCE = Path(github.__file__).parents[1]
LANES = (
    "factory-dependencies",
    "factory-agent-task",
    "factory-issues",
    "factory-errors",
)


def read(path: Path) -> dict:
    """Every value stays a text. Otherwise YAML takes the key `on` for `true`."""
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


SHARED = {lane: read(WORKFLOWS / f"{lane}.yml") for lane in LANES}
JOBS = {name: job for lane in LANES for name, job in SHARED[lane]["jobs"].items()}


def caller(lane: str) -> dict:
    return read(Path(".github/workflows", f"{lane}.yml"))


def writes(job: dict) -> set[str]:
    return {scope for scope, access in job["permissions"].items() if access == "write"}


def steps_with(job: dict, action: str) -> list[dict]:
    return [step for step in job["steps"] if step.get("uses", "").startswith(f"{action}@")]


# --- What all jobs have in common --------------------------------------------


@pytest.mark.parametrize("lane", LANES)
def test_a_shared_workflow_can_do_nothing_by_itself(lane):
    config = SHARED[lane]
    assert set(config["on"]) == {"workflow_call"}
    assert config["permissions"] == {}
    # Tests on a pull request can load a cache from main, so outside code must not write one.
    assert config["cache-mode"] == "none"
    assert all("cache-mode" not in job for job in config["jobs"].values())
    first = next(iter(config["jobs"].values()))
    assert "github.ref == 'refs/heads/main'" in first["if"]


@pytest.mark.parametrize("name", [n for n in JOBS if n != "result"])  # That one runs no program.
def test_every_job_has_both_repositories_side_by_side(name):
    ours, factory = (step["with"] for step in steps_with(JOBS[name], "actions/checkout"))
    assert ours["path"] == "repo" and "repository" not in ours
    # This one, in the version that the caller chose
    assert factory == {
        "path": "factory",
        "repository": "${{ job.workflow_repository }}",
        "ref": "${{ job.workflow_sha }}",
        "persist-credentials": "false",
    }
    # `land` pushes the update, as one of the bots.
    assert name == "land" or ours["persist-credentials"] == "false"
    # The wheel check asks about the Python version it runs on, so that must be the caller's.
    (python,) = steps_with(JOBS[name], "actions/setup-python")
    assert python["with"]["python-version-file"] == "repo/.python-version"


@pytest.mark.parametrize("name", JOBS)
def test_no_job_puts_a_value_into_a_command(name):
    """It could hold a command of its own. A variable cannot."""
    assert all("${{" not in step.get("run", "") for step in JOBS[name]["steps"])


@pytest.mark.parametrize("name", JOBS)
def test_the_caller_can_prepare_only_the_jobs_that_need_it(name):
    """Its script may install packages, so it stays away from the job that merges."""
    prepares = [step["run"] for step in JOBS[name]["steps"] if "prepare.sh" in step.get("run", "")]
    needs_it = name in ("resolve", "task", "investigate")
    assert prepares == [f"sh .github/software-factory/prepare.sh {name}"] * needs_it


PROGRAMS = [p for p in SOURCE.rglob("*.py") if '\nif __name__ == "__main__":' in p.read_text()]


@pytest.mark.parametrize("program", PROGRAMS, ids=lambda path: path.stem)
def test_a_program_starts_by_its_path_without_any_package(program):
    """Two jobs install none, and the agents' job still has to report that it could not."""
    if program.name == "read_keys.py":  # It has its own packages.
        return
    start = f"import runpy; runpy.run_path({str(program)!r})"
    subprocess.run([sys.executable, "-S", "-c", start], check=True, env={})


def test_the_triggers_and_the_dark_factory_use_no_ai():
    """Nothing in there may reach an agent, except by starting its workflow."""
    start = "import runpy, sys; runpy.run_path(sys.argv[1]); print(*sys.modules)"
    programs = [p for name in ("triggers", "dark_factory") for p in (SOURCE / name).glob("*.py")]
    for program in programs:
        command = [sys.executable, "-S", "-c", start, str(program)]
        loaded = subprocess.run(command, check=True, capture_output=True, text=True).stdout.split()
        assert not [name for name in loaded if name.startswith("light_factory")]


def test_every_link_to_a_file_here_works():
    top = SOURCE.parent
    pages = [*top.glob("*.md"), *(top / "docs").glob("*.md"), *(top / "src").rglob("README.md")]
    for page in [*pages, *(top / ".claude").rglob("*.md")]:
        for link in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", page.read_text()):
            assert (page.parent / link).exists(), f"{page.name}: {link}"


def test_every_action_is_one_exact_commit():
    pins = {}
    for path in WORKFLOWS.glob("*.yml"):
        for action, pin in re.findall(r"uses: (\S+?)@(.*)", path.read_text()):
            assert re.fullmatch(r"[0-9a-f]{40} # v\d+\.\d+\.\d+", pin), f"{path.name}: {action}"
            assert pins.setdefault(action, pin) == pin, f"two versions of {action}"


# --- What each lane may do ---------------------------------------------------


def test_updates_keep_write_access_away_from_package_managers():
    jobs = SHARED["factory-dependencies"]["jobs"]
    # `actions` starts another run, or the agent. Nothing may push with the workflow's token.
    access = {name: writes(job) for name, job in jobs.items()}
    land = {"actions", "id-token", "issues"}
    assert access == {
        "plan": {"actions", "issues"},
        "resolve": set(),
        "land": land,
        "result": set(),
    }
    assert jobs["resolve"]["permissions"] == {"contents": "read"}
    for name, job in jobs.items():
        if name == "result":
            continue  # It has no access to anything.
        trusted = name == "land"
        assert ("secrets." in json.dumps(job)) == trusted
        assert job.get("environment") == ("factory" if trusted else None)
        assert bool(steps_with(job, "pnpm/action-setup")) == (name == "resolve")
        assert bool(steps_with(job, "astral-sh/setup-uv")) == (name == "resolve")
        # Every job works on the commit that was planned, even if main moves meanwhile.
        planned = "refs/heads/main" if name == "plan" else "${{ needs.plan.outputs.commit }}"
        assert steps_with(job, "actions/checkout")[0]["with"]["ref"] == planned
    assert "!cancelled()" in jobs["land"]["if"]
    given = jobs["land"]["steps"][-1]["env"]
    # The resolve job could replace the plan, so the hash must come from the plan job.
    assert given["PLAN_SHA256"] == "${{ needs.plan.outputs.plan_sha256 }}"
    # One bot opens the pull request and another one approves it. Nothing starts without both.
    steps = {step["id"]: step for step in jobs["land"]["steps"] if "id" in step}
    for bot, app in (("worker", "FACTORY_APP"), ("reviewer", "REVIEWER_APP")):
        assert f"vars.{app}_CLIENT_ID != ''" in jobs["plan"]["if"]
        assert steps[bot]["with"]["client-id"] == f"${{{{ vars.{app}_CLIENT_ID }}}}"
        assert steps[bot]["with"]["private-key"] == f"${{{{ secrets.{app}_PRIVATE_KEY }}}}"
        assert given[f"{bot.upper()}_TOKEN"] == f"${{{{ steps.{bot}.outputs.token }}}}"
        # The last step reports a bot that could not sign in, so everything up to there has to run.
        assert steps[bot]["continue-on-error"] == "true"
    checkout = steps_with(jobs["land"], "actions/checkout")[0]["with"]
    assert checkout["token"] == "${{ steps.worker.outputs.token || github.token }}"


def test_the_job_that_holds_the_keys():
    job = SHARED["factory-agent-task"]["jobs"]["task"]
    assert job["if"].startswith("github.ref == 'refs/heads/main' && ")
    apps = {"FACTORY_APP_CLIENT_ID", "REVIEWER_APP_CLIENT_ID"}
    assert all(f"vars.{name} != ''" in job["if"] for name in apps)
    assert "vars.FACTORY_AGENTS == 'true'" in job["if"]
    assert job["environment"] == "factory", "the keys, and the identity that Anthropic checks"
    # Only the two bots write to the repository.
    assert writes(job) == {"id-token", "issues"}

    checkout, *steps, install, task, failed = job["steps"]
    # Only the commit of main that the run started on, never the agent's branch.
    assert checkout["with"] == {"path": "repo", "persist-credentials": "false"}
    # The program reads the agent's commit and `main` with Git, also in a private repository.
    assert "gh auth setup-git" in [step.get("run") for step in steps]
    # Only the step that needs the keys has them, and everything is installed by then.
    assert all("secrets." not in json.dumps(step) for step in (*steps, install, failed))
    assert install["run"] == "uv sync --locked --no-dev --project ../factory"
    python = '"$GITHUB_WORKSPACE/factory/.venv/bin/python"'
    assert task["run"] == f"{python} ../factory/src/light_factory/agent_task.py"
    code = "".join(
        (SOURCE / "light_factory" / name).read_text()
        for name in ("agent_task.py", "platforms/claude.py", "platforms/codex.py")
    )
    asked = set(re.findall(r'os\.environ\["(\w+)"\]', code))
    needed = {name for name in asked if not name.startswith(("GITHUB_", "ACTIONS_"))}
    keys = {name.replace("CLIENT_ID", "PRIVATE_KEY") for name in apps}
    needed |= {
        claude_gha.KEY,
        "FACTORY_AGENT_MERGES",
        "GH_TOKEN",
        "MODEL",
        "OP_SERVICE_ACCOUNT_TOKEN",
    }
    assert needed | apps | keys == set(task["env"])
    # A task that stopped must not fail the run, because that can stop a deploy. The issue must come
    # all the same. Any other step still fails the run, above all the one that opens the issue.
    assert [step for step in job["steps"] if "continue-on-error" in step] == [task]
    assert task["continue-on-error"] == "true" and task["id"] == "task"
    assert failed["if"] == "${{ failure() || steps.task.outcome == 'failure' }}"
    assert failed["run"] == "python ../factory/src/light_factory/report_failure.py"
    assert failed["env"]["TASK"] == "${{ inputs.task }}", "for a retry"
    assert failed["env"]["MODEL"] == task["env"]["MODEL"] == "${{ inputs.model }}"
    assert failed["env"]["REASON"] == "${{ steps.task.outputs.reason }}"
    # The last step still has to run when the time is over.
    assert int(task["timeout-minutes"]) + 15 < int(job["timeout-minutes"]) <= 360


def test_the_errors_have_a_key_of_their_own():
    job, *others = SHARED["factory-errors"]["jobs"].values()
    assert "secrets." not in json.dumps(others) and not any(writes(other) for other in others)
    assert job["environment"] == "factory-logfire", "not the one with the keys of the bots"
    # It starts the agents, and it lists the errors that have to wait for the owner.
    needs = {"actions": "write", "contents": "read", "issues": "write", "pull-requests": "read"}
    assert job["permissions"] == needs


def test_the_names_of_the_jobs_say_what_became_of_the_errors():
    """The phone app of GitHub shows nothing else, and for a skipped job the code of its name."""
    jobs = SHARED["factory-errors"]["jobs"]
    assert jobs["agent"]["name"].startswith("${{ needs.investigate.outputs.answer || '")
    assert "answer" in jobs["investigate"]["outputs"]
    assert jobs["agent"]["if"] == "${{ always() && needs.investigate.result != 'skipped' }}"
    waits = int(jobs["agent"]["timeout-minutes"])
    assert errors_follow.MINUTES + 5 < waits, "it ends by itself, with a result for the last job"


@pytest.mark.parametrize("lane", LANES)
def test_the_last_job_says_what_happened(lane):
    jobs = SHARED[lane]["jobs"]
    *before, last = jobs
    assert last == "result"
    job, first = jobs[last], before[-1] if lane == "factory-errors" else before[0]
    needs = [job["needs"]] if isinstance(job["needs"], str) else job["needs"]
    assert needs == ([first] if lane == "factory-errors" else before), "it comes last"
    assert job["if"] == f"${{{{ always() && needs.{first}.result != 'skipped' }}}}"
    # The same in all of them, except for the jobs that it asks.
    ((step),) = job["steps"]
    assert step["name"] == "What happened" and job["permissions"] == {}
    assert step["run"] == """printf '%s\\n' "$STORY" | tee -a "$GITHUB_STEP_SUMMARY\""""
    for text, output in ((job["name"], "result"), (step["env"]["STORY"], "story")):
        asked = re.findall(rf"needs\.(\w+)\.outputs\.{output} \|\| ", text)
        assert asked and text.endswith("' }}")
        for name in asked:
            (teller,) = [
                one
                for one in jobs[name]["steps"]
                if f".{output} " in jobs[name]["outputs"][output]
                and one.get("id") == jobs[name]["outputs"][output].split(".")[1]
            ]
            assert ".py" in teller["run"]


def test_the_job_that_attaches_screenshots_runs_nothing_else():
    job = SHARED["factory-agent-task"]["jobs"]["screenshots"]
    assert "environment" not in job and "secrets." not in json.dumps(job)
    assert job["permissions"] == {"contents": "write", "pull-requests": "write"}
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert runs == ["python ../factory/src/light_factory/attach_screenshots.py"]
    # Also after a task that failed, but not when the agents are off, or on another branch.
    assert job["needs"] == "task"
    assert job["if"] == "${{ always() && needs.task.result != 'skipped' }}"


def test_only_the_label_or_a_retry_starts_the_agents():
    job, _ = SHARED["factory-issues"]["jobs"].values()
    assert f"github.event.label.name == '{issues.LABEL}'" in job["if"]
    assert "environment" not in job and "secrets." not in json.dumps(job)
    assert job["permissions"] == {"actions": "write", "contents": "read", "issues": "write"}
    # What GitHub allows for a pull request from a fork must never start it.
    events = {"issues": {"types": ["labeled"]}, "issue_comment": {"types": ["created"]}}
    assert caller("factory-issues")["on"] == events
    # Other comments must not start a machine. The program checks who wrote this one.
    assert "startsWith(github.event.comment.body, 'retry')" in job["if"]
    assert f"github.event.issue.user.login == '{needs_help.BOT}'" in job["if"]


# --- The files that a repository copies --------------------------------------


@pytest.mark.parametrize("lane", LANES)
def test_githubs_list_shows_the_factorys_workflows_together(lane):
    assert caller(lane)["name"] == SHARED[lane]["name"]
    assert SHARED[lane]["name"].startswith("factory-")


@pytest.mark.parametrize("lane", LANES)
def test_a_scheduled_run_says_what_it_is(lane):
    """Otherwise GitHub gives it the title of the newest commit on main."""
    config = caller(lane)
    if "schedule" in config["on"]:
        assert "'schedule' && 'Scheduled'" in config["run-name"]


def test_the_picture_in_the_readme_is_current():
    """It is drawn by hand, so nothing else notices a new name or time."""
    picture = (WORKFLOWS.parents[1] / "docs/workflows.svg").read_text()
    for lane in LANES:
        config = caller(lane)
        assert f">{config['name']}</text>" in picture
        for start in config["on"].get("schedule", []):
            minute, hour, *_ = start["cron"].split()
            first, _, every = hour.partition("/")
            assert f"{int(first.split('-')[0]):02}:{int(minute):02}" in picture
            assert not every or f"every {every} hours" in picture


@pytest.mark.parametrize("lane", LANES)
def test_the_example_calls_each_workflow_correctly(lane):
    """GitHub finds out only when a run starts, and then nothing runs."""
    config, needs = caller(lane), SHARED[lane]["on"]["workflow_call"]
    assert config["permissions"] == {} and config["cache-mode"] == "none"
    (job,) = config["jobs"].values()
    ours = f"EmilioEsposito/software-factory/.github/workflows/{lane}.yml"
    assert job["uses"] == f"{ours}@main"
    needs = {"inputs": {}, "secrets": {}} | (needs or {})
    required = {name for name, about in needs["inputs"].items() if about.get("required") == "true"}
    assert required <= job.get("with", {}).keys() <= needs["inputs"].keys()
    # A secret of the environment arrives only if the caller names it, although it is empty there.
    assert job.get("secrets", {}) == {
        name: f"${{{{ secrets.{name} }}}}" for name in needs["secrets"]
    }
    # The most that one of the jobs asks for. With less, GitHub refuses the run.
    most = {}
    for called in SHARED[lane]["jobs"].values():
        for scope, access in called["permissions"].items():
            most[scope] = "write" if "write" in (access, most.get(scope)) else "read"
    assert job["permissions"] == most


def test_the_example_leaves_only_version_files_to_the_bots():
    everything, *lines = [
        line.split()
        for line in Path(".github/CODEOWNERS").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert everything == ["*", f"@{SETTINGS.owner}"]
    apps = {f"{app}/package.json" for app in SETTINGS.updates.tested_apps}
    versions = {"package.json", *apps, *lockfiles.LOCKS, *lockfiles.MANIFESTS}
    assert sorted(lines) == sorted([f"/{path}"] for path in versions)


def test_what_a_person_can_type_is_the_same_in_both_files():
    for lane in set(LANES) - {"factory-issues"}:  # an event starts it
        typed = caller(lane)["on"]["workflow_dispatch"]["inputs"]
        needs = SHARED[lane]["on"]["workflow_call"]["inputs"]
        if lane == "factory-agent-task":  # GitHub has no list to pick from between two workflows.
            assert typed.pop("model")["description"] == needs["model"]["description"]
        assert typed == {name: needs[name] for name in typed}


def test_a_person_can_pick_every_model_that_can_be_a_worker():
    model = caller("factory-agent-task")["on"]["workflow_dispatch"]["inputs"]["model"]
    first, *others = model["options"]
    assert first == model["default"] == agent_task.USUAL
    assert sorted(others) == sorted(
        f"{name}/{one}"
        for name, platform in agent_task.PLATFORMS.items()
        if "worker" in platform.ROLES
        for one in platform.MODELS
    )


def test_the_programs_start_the_files_of_the_caller(monkeypatch):
    commands = []
    monkeypatch.setattr(github, "run", lambda *command: commands.append(command) or "[]")
    monkeypatch.setenv("AGENT_IS_ON", "true")
    update_dependencies.start_run("owner/repo", ["npm:webby"], 3)
    github.ask_agent("owner/repo", [("Upgrade `a` to 2", "Task a")])
    started = [command[3:] for command in commands if command[1:3] == ("workflow", "run")]
    assert [file for file, *_ in started] == ["factory-dependencies.yml", "factory-agent-task.yml"]
    for file, *words in started:
        given = {word.split("=")[0] for word in words[words.index("-f") + 1 :: 2]}
        assert (
            given
            <= read(Path(".github/workflows", file))["on"]["workflow_dispatch"]["inputs"].keys()
        )


def test_the_agents_get_one_task_after_the_other():
    config = caller("factory-agent-task")
    assert set(config["on"]) == {"workflow_dispatch"}
    assert config["run-name"] == "${{ inputs.title }}", "the factory looks for a task by this name"
    # Without `max`, GitHub drops all waiting tasks but the newest one.
    assert config["concurrency"]["queue"] == "max"
    assert config["concurrency"]["cancel-in-progress"] == "false"


def test_updates_run_every_day_and_one_at_a_time():
    config = caller("factory-dependencies")
    assert set(config["on"]) == {"schedule", "workflow_dispatch"}
    assert config["concurrency"]["cancel-in-progress"] == "false"
