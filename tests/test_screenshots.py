"""Offline checks for the screenshots in a pull request."""

import base64
import json
import re
from pathlib import Path

import pytest
from test_factory_agent import (  # noqa: F401 - the fixtures
    UPGRADE,
    agree,
    cloud,
    hub,
    published,
    repositories,
)

import factory_agent
import screenshots
from screenshots import File, Screenshots
from settings import FactoryError

PNG = b"\x89PNG\r\n\x1a\n"
WHEN = ("before", "after")


def file(name: str, content: bytes = PNG, size: int | None = None) -> File:
    return File(name, len(content) if size is None else size, lambda: content)


class Objects:
    """What GitHub stores. It names an object by its number."""

    def __init__(self):
        self.made, self.refs, self.refuses = [], {}, ""
        self.attaches, self.attached = False, []

    def __call__(self, _, method: str, path: str, *rest: str) -> str:
        what = path.removeprefix("repos/owner/repo/git/")
        if what.endswith("/attachment-uploads"):
            if not self.attaches:
                raise FactoryError("`gh api` failed: Not Found")
            assert what == "repositories/99/pulls/7/artifacts/attachment-uploads"
            return json.dumps({"upload_token": "a b", **json.loads(Path(rest[-1]).read_text())})
        if what.startswith("https://uploads.github.com/"):
            assert "upload_token=a+b" in what and "repository_id=99" in what
            self.attached.append(Path(rest[-1]).read_bytes())
            link = f"https://github.com/user-attachments/assets/a-{len(self.attached)}"
            return json.dumps({"url": link})
        if self.refuses and what.startswith(self.refuses):
            raise FactoryError("`gh api` failed: [x](https://evil.example)")
        data = json.loads(Path(rest[-1]).read_text())
        if what.startswith("refs"):
            name = data.get("ref") or f"{what}"
            assert (method == "PATCH") == (name in self.refs)
            self.refs[name] = data["sha"]
            return json.dumps({"ref": name, "object": {"sha": data["sha"]}})
        self.made.append((what, data))
        return json.dumps({"sha": str(len(self.made))})

    def blobs(self) -> list[bytes]:
        return [base64.b64decode(d["content"]) for what, d in self.made if what == "blobs"]


@pytest.fixture
def objects(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "99")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    return Objects()


def shown(objects: Objects, *files: File) -> str:
    found = Screenshots("42-1")
    found.add([*files], 7, objects)
    return found.put_into("It moves.")


def test_before_and_after_stand_side_by_side(objects):
    names = ("page-phone-before.png", "page-phone-after.png", "page-steps.mp4", "menu-after.png")
    mp4 = b"\0\0\0\x18ftypmp42"
    text = shown(objects, *(file(n, mp4 if n.endswith("mp4") else PNG + n.encode()) for n in names))
    link = "https://github.com/owner/repo/blob/6"  # after four files and their folder
    pair = [f"![Page phone {when}]({link}/page-phone-{when}.png?raw=true)" for when in WHEN]
    assert "| " + " | ".join(pair) + " |" in text
    assert "**Page phone**" in text
    assert f"[Watch the video]({link}/page-steps.mp4)" in text
    assert f"![Menu after]({link}/menu-after.png?raw=true)" in text
    assert objects.refs == {"refs/screenshots/42-1": "6"}


@pytest.mark.parametrize(
    "bad, says",
    [
        (file("page](https://evil.example).png"), "does not follow the rules"),
        (file("page.svg", b"<svg onload=x>"), "does not follow the rules"),
        (file("page.png", b"<html>"), "`page.png` is not what its name says"),
        (file("page.png", size=screenshots.MAX_SIZE + 1), "`page.png` is larger than 10 MB"),
    ],
)
def test_only_real_pictures_leave_the_container(objects, bad, says):
    text = shown(objects, bad)
    assert says in text and not objects.made
    assert "evil" not in text


def test_attachments_show_in_the_phone_app_and_the_repository_keeps_a_copy(objects):
    objects.attaches, mp4 = True, b"\0\0\0\x18ftypmp42"
    text = shown(objects, file("a-after.png"), file("a-before.png", PNG + b"1"), file("b.mp4", mp4))
    link = "https://github.com/user-attachments/assets/a-"
    assert f"| ![A before]({link}2) | ![A after]({link}1) |" in text
    assert f"**B**\n\n{link}3\n" in text and "blob/" not in text
    assert objects.attached == objects.blobs() and "refs/screenshots/42-1" in objects.refs


def test_there_is_a_limit_for_one_task(objects):
    text = shown(objects, *(file(f"page-{n}.png", PNG + bytes([n])) for n in range(20)))
    assert len(objects.blobs()) == screenshots.MAX_FILES and "more than 12 files" in text


def test_after_a_fix_only_what_is_new_is_uploaded(objects):
    found = Screenshots("42-1")
    found.add([file("a-before.png"), file("a-after.png", PNG + b"old")], 7, objects)
    first = found.put_into("It moves.")
    found.add([file("a-before.png"), file("a-after.png", PNG + b"new")], 7, objects)
    second = found.put_into(first)
    assert objects.blobs() == [PNG + b"old", PNG, PNG + b"new"]
    old, new = (data for what, data in objects.made if what == "commits")
    assert old["parents"] == [] and new["parents"] == ["4"]
    assert second.count("## Screenshots") == 1 and second.startswith("It moves.\n\n<!--")
    assert (
        set(re.findall(r"blob/(\d+)/", second)) == {objects.refs["refs/screenshots/42-1"]} == {"7"}
    )


def test_a_later_task_replaces_only_what_failed(objects):
    def after(body: str, task: str, *files: File) -> str:
        found = Screenshots(task)
        found.add([*files], 7, objects)
        return found.put_into(body)

    seen = after("It moves.", "1-1", file("page-after.png"))
    failed = after(seen, "2-1", file("menu.png", b"<html>"))
    assert "`menu.png` is not" in failed
    fixed = after(failed, "3-1", file("menu.png"))
    assert "`menu.png` is not" not in fixed and fixed.startswith(seen) and "3-1" in fixed


def test_a_change_that_nobody_sees_gets_no_section(objects):
    assert shown(objects) == "It moves."


@pytest.mark.parametrize("refuses", ["blobs", "trees", "commits", "refs"])
def test_what_github_refuses_is_said_without_its_words(objects, refuses):
    objects.refuses = refuses
    text = shown(objects, file("page-before.png"))
    assert "did not get to GitHub." in text and "![" not in text and "evil" not in text


@pytest.mark.parametrize("refuses", ["", "blobs"])
def test_the_reviewer_sees_them_and_a_refusal_does_not_stop_the_task(
    cloud,  # noqa: F811
    hub,  # noqa: F811
    agree,  # noqa: F811
    objects,
    monkeypatch,
    refuses,
):
    def as_bot(token, *command):
        if "--input" in command:
            assert command[:2] == ("gh", "api") and "worker" in token
            return objects(*command[2:])
        return known(token, *command)

    known, objects.refuses = factory_agent.github.as_bot, refuses
    monkeypatch.setattr(factory_agent.github, "as_bot", as_bot)
    cloud.files = [("page-before.png", PNG)]
    assert factory_agent.main() == 0
    assert hub.git("show", "main:package.json") == UPGRADE["package.json"].strip()
    link = "![Page before](https://github.com/owner/repo/blob/3/page-before.png?raw=true)"
    says = "`page-before.png` did not get to GitHub." if refuses else link
    assert says in hub.pulls[0]["body"] and says in cloud.messages(2)[0]


def test_a_mistake_with_them_does_not_stop_the_task(cloud, hub, agree, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(Screenshots, "add", lambda *a: 1 / 0)
    assert factory_agent.main() == 0
    assert hub.pulls[0]["body"] == "It moves."
    assert "The screenshots did not get to GitHub: ZeroDivisionError" in capsys.readouterr().out
