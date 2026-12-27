"""Offline checks for what a repository tells the factory about itself."""

import tomllib
from datetime import date

import pytest

from helpers.settings import FOLDER, SETTINGS, FactoryError, Hold, Settings, read

TEXT = (FOLDER / "settings.toml").read_text()


def test_the_example_has_everything():
    assert SETTINGS.owner == "octocat"
    assert SETTINGS.updates.python == [".", "apps/connector"]
    assert SETTINGS.holds == {
        "vite": Hold(date(2026, 6, 30), "vite 9 cannot build the web app yet")
    }


def test_a_repository_can_have_no_holds_and_no_deploys():
    text = TEXT[: TEXT.index("vite = ")] + TEXT[TEXT.index("[agents]") :]
    text = text.replace('deploys = ["production / api", "production / web"]', "deploys = []")
    found = read(Settings, tomllib.loads(text), "settings.toml")
    assert found.holds == {} and found.deploys == []


def test_a_repository_without_the_newest_setting_still_works():
    line = next(line for line in TEXT.splitlines() if line.startswith("worker_mcps"))
    found = read(Settings, tomllib.loads(TEXT.replace(line, "")), "settings.toml")
    assert found.agents.worker_mcps == []


@pytest.mark.parametrize(
    ("old", "new", "says"),
    [
        # A typing error in a name could otherwise switch off a rule without a word.
        ("owner_packages", "owner_package", "settings.toml, agents needs exactly these names: "),
        ("[holds]", "[hold]", "settings.toml needs exactly these names: owner, deploys, updates, "),
        ('worker = "claude"\n', "", "settings.toml, agents needs exactly these names: worker, "),
        ('owner = "octocat"', 'owner = ["octocat"]', "settings.toml, owner needs a str"),
        ('["apps/web"]', '"apps/web"', "settings.toml, updates, tested_apps needs a list"),
        ('["apps/web"]', "[1]", "settings.toml, updates, tested_apps needs a str"),
        ("2026-06-30", '"2026-06-30"', "settings.toml, holds, vite, until needs a date"),
        ("2026-06-30", "2026-06-30T00:00:00Z", "settings.toml, holds, vite, until needs a date"),
        ("vite = {", "vite = 1 # {", "settings.toml, holds, vite needs a table"),
    ],
)
def test_a_wrong_setting_is_refused(old, new, says):
    assert TEXT.count(old) == 1
    with pytest.raises(FactoryError) as refused:
        read(Settings, tomllib.loads(TEXT.replace(old, new)), "settings.toml")
    assert str(refused.value).startswith(says)
