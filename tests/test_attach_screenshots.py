"""Offline checks for the attachments that replace the screenshots in a pull request."""

import base64
import json
from pathlib import Path

import pytest

from light_factory import attach_screenshots
from shared import github
from shared.settings import FactoryError

BLOB = "https://github.com/owner/repo/blob/c1"
LINK = "https://github.com/user-attachments/assets/a-"
BODY = f"""It moves.

<!-- screenshots 42-1 -->

| Before | After |
| --- | --- |
| ![A before]({BLOB}/a-before.png?raw=true) | ![A after]({BLOB}/a-after.png?raw=true) |

[Watch the video]({BLOB}/b.mp4)

<!-- end screenshots 42-1 -->"""


class GitHub:
    def __init__(self):
        self.body, self.uploads, self.changed, self.refuses = BODY, [], None, False

    def __call__(self, *command: str) -> str:
        assert command[:2] == ("gh", "api")
        path = command[2]
        if path == "-X" and command[3] == "PATCH":
            assert command[4] == "repos/owner/repo/pulls/7"
            self.changed = command[-1].removeprefix("body=")
            return "{}"
        if path == "-X":
            content = Path(command[command.index("--input") + 1]).read_bytes()
            return json.dumps(self.post(command[4], content))
        return json.dumps(self.get(path))

    def post(self, path: str, content: bytes) -> dict:
        if self.refuses:
            raise FactoryError("Not Found")
        if path == "repositories/99/pulls/7/artifacts/attachment-uploads":
            assert json.loads(content)["size"] == 3
            return {"upload_token": "a b"}
        assert path.startswith("https://uploads.github.com/") and "upload_token=a+b" in path
        self.uploads.append(content)
        return {"url": f"{LINK}{len(self.uploads)}"}

    def get(self, path: str):
        pull = {"number": 7, "body": self.body, "html_url": "the pull request"}
        if "matching-refs" in path:
            assert path.endswith("/screenshots/42-"), "not those of run 421"
            return [{"ref": "refs/screenshots/42-1", "object": {"sha": "c1"}}]
        if "/pulls?" in path:
            return [{"number": 8, "body": None}, pull]
        if "/git/trees/c1" in path:
            names = ("a-after.png", "a-before.png", "b.mp4", "unused.png")
            return {"tree": [{"path": n, "sha": n, "size": 3} for n in names]}
        if "/git/blobs/" in path:
            return {"content": base64.b64encode(path[-3:].encode()).decode()}
        return pull


@pytest.fixture
def hub(monkeypatch):
    hub = GitHub()
    monkeypatch.setattr(github, "run", hub)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_REPOSITORY_ID", "99")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("RUN", "42")
    return hub


def test_attachments_replace_only_the_links(hub):
    attach_screenshots.main()
    assert f"| ![A before]({LINK}2) | ![A after]({LINK}1) |\n\n{LINK}3\n\n<!-- end" in hub.changed
    assert "blob/" not in hub.changed and hub.changed.startswith("It moves.")
    assert hub.uploads == [b"png", b"png", b"mp4"], "not the one that the text does not show"


def test_a_second_run_changes_nothing(hub):
    attach_screenshots.main()
    hub.body, hub.changed = hub.changed, None
    attach_screenshots.main()
    assert hub.changed is None and len(hub.uploads) == 3


def test_a_refusal_leaves_the_text_as_it_is(hub):
    hub.refuses = True
    with pytest.raises(FactoryError):
        attach_screenshots.main()
    assert hub.changed is None


def test_a_task_without_a_pull_request_is_no_mistake(hub, capsys):
    hub.body = "Another one"
    attach_screenshots.main()
    assert hub.changed is None and "No pull request" in capsys.readouterr().out
