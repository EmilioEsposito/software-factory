"""Offline checks for the screenshots in a pull request."""

import io
import json
import urllib.error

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


def file(name: str, content: bytes = PNG, size: int | None = None) -> File:
    return File(name, len(content) if size is None else size, lambda: content)


@pytest.fixture
def github_takes(monkeypatch):
    """GitHub gives each upload a number."""
    taken = []

    def upload(name, content, token):
        taken.append(name)
        return f"https://github.com/user-attachments/assets/{len(taken)}"

    monkeypatch.setattr(screenshots, "upload", upload)
    return taken


def shown(*files: File) -> str:
    found = Screenshots("42-1")
    found.add([*files], lambda: "a-token")
    return found.put_into("It moves.")


def test_before_and_after_stand_side_by_side(github_takes):
    names = ("page-phone-before.png", "page-phone-after.png", "page-steps.mp4", "menu-after.png")
    mp4 = b"\0\0\0\x18ftypmp42"
    text = shown(*(file(n, mp4 if n.endswith("mp4") else PNG + n.encode()) for n in names))
    link = "https://github.com/user-attachments/assets"
    assert f"| ![Page phone before]({link}/3) | ![Page phone after]({link}/2) |" in text
    assert "**Page phone**" in text
    assert f"\n\n{link}/4\n\n" in text  # a player, because the address stands alone
    assert f"![Menu after]({link}/1)" in text


@pytest.mark.parametrize(
    "bad, says",
    [
        (file("page](https://evil.example).png"), "does not follow the rules"),
        (file("page.svg", b"<svg onload=x>"), "does not follow the rules"),
        (file("page.png", b"<html>"), "`page.png` is not what its name says"),
        (file("page.png", size=screenshots.MAX_SIZE + 1), "`page.png` is larger than 10 MB"),
    ],
)
def test_only_real_pictures_leave_the_container(github_takes, bad, says):
    text = shown(bad)
    assert says in text and not github_takes
    assert "evil" not in text


def test_there_is_a_limit_for_one_task(github_takes):
    text = shown(*(file(f"page-{n}.png", PNG + bytes([n])) for n in range(20)))
    assert len(github_takes) == screenshots.MAX_FILES and "more than 12 files" in text


def test_after_a_fix_only_what_is_new_is_uploaded(github_takes):
    found = Screenshots("42-1")
    found.add([file("a-before.png"), file("a-after.png", PNG + b"old")], lambda: "a-token")
    first = found.put_into("It moves.")
    found.add([file("a-before.png"), file("a-after.png", PNG + b"new")], lambda: "a-token")
    second = found.put_into(first)
    assert github_takes == ["a-after.png", "a-before.png", "a-after.png"]
    assert second.count("## Screenshots") == 1 and second.startswith("It moves.\n\n<!--")
    assert "assets/3)" in second and "assets/1)" not in second


def test_a_change_that_nobody_sees_gets_no_section():
    assert shown() == "It moves."


def test_the_upload_goes_to_github_as_the_bot(monkeypatch):
    sent = []

    def urlopen(request, timeout):
        sent.append(request)
        return io.BytesIO(json.dumps({"url": answer}).encode())

    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "7")
    monkeypatch.setattr(screenshots.urllib.request, "urlopen", urlopen)
    answer = "https://github.com/user-attachments/assets/ab-12"
    assert screenshots.upload("page.jpg", b"x", "a-token") == answer
    (request,) = sent
    assert request.full_url == (
        f"{screenshots.UPLOADS}?name=page.jpg&content_type=image%2Fjpeg&repository_id=7"
    )
    assert request.data == b"x" and request.headers["Authorization"] == "Bearer a-token"
    answer = "https://evil.example/a.png"
    with pytest.raises(FactoryError, match="no address"):
        screenshots.upload("page.jpg", b"x", "a-token")


def test_the_reviewer_sees_them_and_a_refusal_does_not_stop_the_task(
    cloud,  # noqa: F811
    hub,  # noqa: F811
    agree,  # noqa: F811
    monkeypatch,
):
    def refuse(request, timeout):
        if not getattr(request, "full_url", request).startswith(screenshots.UPLOADS):
            return known(request, timeout=timeout)
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    known = screenshots.urllib.request.urlopen
    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "7")
    monkeypatch.setattr(screenshots.urllib.request, "urlopen", refuse)
    cloud.files = [("page-before.png", PNG)]
    assert factory_agent.main() == 0
    assert hub.git("show", "main:package.json") == UPGRADE["package.json"].strip()
    says = "`page-before.png` did not get to GitHub: GitHub answered 404."
    assert says in hub.pulls[0]["body"] and says in cloud.messages(2)[0]


def test_a_mistake_with_them_does_not_stop_the_task(cloud, hub, agree, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(Screenshots, "add", lambda *a: 1 / 0)
    assert factory_agent.main() == 0
    assert hub.pulls[0]["body"] == "It moves."
    assert "The screenshots did not get to GitHub: ZeroDivisionError" in capsys.readouterr().out
