"""The last step of the agents' job, as a real process: a mistake in the settings shows on import."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import github
from settings import FOLDER

PROGRAM = Path(github.__file__).with_name("report_failure.py")
FILE = f"{FOLDER}/settings.toml"
TEXT = Path(FILE).read_text()
# Stands in for GitHub: it notes each call, and it refuses an unknown name as GitHub does.
GH = f"""#!{sys.executable}
import json, sys
with open("calls", "a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
if "nobody" in sys.argv:
    sys.exit("'nobody' not found")
print("[]")
"""


@pytest.fixture
def issue(tmp_path):
    """Run the step with this text as the settings, and return the calls that make an issue."""

    def report(settings: str | None, reason: str = "") -> list[list[str]]:
        (tmp_path / FOLDER).mkdir(parents=True)
        if settings is not None:
            (tmp_path / FILE).write_text(settings)
        (tmp_path / "gh").write_text(GH)
        (tmp_path / "gh").chmod(0o755)
        about = {"TITLE": "Upgrade `jose`", "REASON": reason, "GITHUB_RUN_ID": "42"}
        about |= {"GITHUB_REPOSITORY": "owner/repo", "PATH": f"{tmp_path}:{os.environ['PATH']}"}
        # -S leaves out every installed package, because their installation may have failed.
        subprocess.run([sys.executable, "-S", PROGRAM], cwd=tmp_path, env=about, check=True)
        calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
        return [call for call in calls if call[:2] == ["issue", "create"]]

    return report


def body(call: list[str]) -> str:
    return call[call.index("--body") + 1]


@pytest.mark.parametrize(
    ("reason", "says"),
    [("the tests failed", "the tests failed"), ("", "the run stopped early")],
)
def test_it_opens_the_issue(issue, reason, says):
    (call,) = issue(TEXT, reason)
    assert f"Upgrade 'jose': {says}\n" in body(call)
    assert call[-2:] == ["--assignee", "octocat"]


@pytest.mark.parametrize(
    ("old", "new", "says"),
    [
        ("owner_packages", "owner_package", f"{FILE}, agents needs exactly these names: worker, "),
        ("[holds]", "[holds", f"{FILE} cannot be read: "),
    ],
)
def test_it_names_a_mistake_in_the_settings(issue, old, new, says):
    assert TEXT.count(old) == 1
    (call,) = issue(TEXT.replace(old, new))
    assert f"Upgrade 'jose': {says}" in body(call)
    assert call[-2:] == ["--assignee", "octocat"], "the owner still has to hear of it"


@pytest.mark.parametrize("settings", [None, TEXT.replace('owner = "octocat"\n', "")])
def test_it_opens_the_issue_without_an_owner(issue, settings):
    (call,) = issue(settings)
    assert FILE in body(call) and "--assignee" not in call


def test_a_wrong_owner_does_not_stop_the_issue(issue):
    refused, call = issue(TEXT.replace("octocat", "nobody", 1))
    assert "--assignee" in refused and "--assignee" not in call
