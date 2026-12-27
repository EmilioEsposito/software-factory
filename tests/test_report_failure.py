"""The last step of the agents' job, as a real process: a mistake in the settings shows on import."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from shared import github
from shared.settings import FOLDER

PROGRAM = Path(github.__file__).parents[1] / "light_factory/report_failure.py"
FILE = f"{FOLDER}/settings.toml"
TEXT = Path(FILE).read_text()
# Stands in for GitHub: it notes each call, and it refuses an unknown name as GitHub does.
GH = f"""#!{sys.executable}
import json, sys
with open("calls", "a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
if "assignees[]=nobody" in sys.argv:
    sys.exit("'nobody' not found")
print('{{"number": 7}}' if "-f" in sys.argv else "[]")
"""


@pytest.fixture
def issue(tmp_path):
    """Run the step with this text as the settings, and return the new issue and who gets it."""

    def report(settings: str | None, reason: str = "") -> tuple[str, str, list[str]]:
        (tmp_path / FOLDER).mkdir(parents=True)
        if settings is not None:
            (tmp_path / FILE).write_text(settings)
        (tmp_path / "gh").write_text(GH)
        (tmp_path / "gh").chmod(0o755)
        about = {"TITLE": "Upgrade `jose`", "TASK": "Do it.", "MODEL": "", "REASON": reason}
        about |= {"GITHUB_RUN_ID": "42"}
        about |= {"GITHUB_REPOSITORY": "owner/repo", "PATH": f"{tmp_path}:{os.environ['PATH']}"}
        # -S leaves out every installed package, because their installation may have failed.
        subprocess.run([sys.executable, "-S", PROGRAM], cwd=tmp_path, env=about, check=True)
        calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
        listed, made, *assigned = calls
        assert listed[1].startswith("repos/owner/repo/issues?creator=github-actions")
        assert made[1] == "repos/owner/repo/issues"
        title, body = (made[n].partition("=")[2] for n in (3, 5))
        return title, body, [call[-1] for call in assigned]

    return report


@pytest.mark.parametrize(
    ("reason", "says"),
    [("the tests failed", "the tests failed"), ("", "the run stopped early")],
)
def test_it_opens_the_issue(issue, reason, says):
    title, body, assigned = issue(TEXT, reason)
    assert title == "Factory needs help: Upgrade `jose`"
    assert body.startswith("@octocat ") and f"\n> `{says}`\n" in body
    assert assigned == ["assignees[]=octocat"]


@pytest.mark.parametrize(
    ("old", "new", "says"),
    [
        ("owner_packages", "owner_package", f"{FILE}, agents needs exactly these names: worker, "),
        ("[holds]", "[holds", f"{FILE} cannot be read: "),
    ],
)
def test_it_names_a_mistake_in_the_settings(issue, old, new, says):
    assert TEXT.count(old) == 1
    _, body, assigned = issue(TEXT.replace(old, new))
    assert f"> `{says}" in body
    assert assigned == ["assignees[]=octocat"], "the owner still has to hear of it"


@pytest.mark.parametrize("settings", [None, TEXT.replace('owner = "octocat"\n', "")])
@pytest.mark.parametrize("owners", ["", "# All\n*   @hubot\n/uv.lock\n", "* @octo-org/team\n"])
def test_without_an_owner_the_code_owner_gets_it(issue, tmp_path, settings, owners):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/CODEOWNERS").write_text(owners)
    _, body, assigned = issue(settings)
    assert FILE in body
    assert assigned == (["assignees[]=hubot"] if "hubot" in owners else [])
    assert body.startswith("@hubot **" if "hubot" in owners else "**")


def test_a_wrong_owner_does_not_stop_the_issue(issue):
    title, *_ = issue(TEXT.replace("octocat", "nobody", 1))
    assert title
