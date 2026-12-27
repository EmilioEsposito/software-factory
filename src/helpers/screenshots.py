"""Put what the worker saw, before and after its change, into the pull request.

The worker saves pictures and short videos in its container, and its platform hands them over. This
program stores them in the repository as the worker's bot, because the worker itself cannot. They only
help the owner to decide, so no problem with them ever stops a task.

GitHub's own uploads, which `gh pr create --attach` uses, answer a bot with 404. So the files go into a
commit that no branch holds. It has a reference outside `refs/heads`, which keeps it alive and which no
normal clone fetches. After the task, `attach_screenshots.py` shows a second copy as attachments.

The owner wants to keep these references for good: without one, GitHub can drop the pictures, and the
pull requests that link to them lose their proof. So no cleanup may delete anything under
`refs/screenshots/`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from typing import NamedTuple

from helpers import github
from helpers.settings import FactoryError

FOLDER = "screenshots"  # inside the folder that the platform publishes
MAX_FILES = 12  # for one task
MAX_SIZE = 10 * 2**20
VIDEOS = ("mp4", "webm")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\.(png|jpg|gif|webp|mp4|webm)")
SECTION = re.compile(r"\s*<!-- screenshots (\S+) -->.*?<!-- end screenshots \1 -->", re.DOTALL)


class File(NamedTuple):
    """One that the worker saved. Only its size is known until somebody reads it."""

    name: str
    size: int
    read: Callable[[], bytes]


def is_real(kind: str, content: bytes) -> bool:
    """Whether a file is what its name says. The container can write anything into it."""
    match kind:
        case "png":
            return content.startswith(b"\x89PNG\r\n\x1a\n")
        case "jpg":
            return content.startswith(b"\xff\xd8\xff")
        case "gif":
            return content.startswith((b"GIF87a", b"GIF89a"))
        case "webp":
            return content[:4] == b"RIFF" and content[8:12] == b"WEBP"
        case "mp4":
            return content[4:8] == b"ftyp"
    return content.startswith(b"\x1a\x45\xdf\xa3")  # webm


class Screenshots:
    """Those of one task. After a fix, a file with the same name replaces the one before it."""

    def __init__(self, task: str):
        self.start, self.end = f"<!-- screenshots {task} -->", f"<!-- end screenshots {task} -->"
        self.ref = f"screenshots/{task}"
        self.files: dict[str, str] = {}  # each name, with GitHub's name for its content
        self.known: dict[str, str] = {}  # the same names, by what is in the file
        self.commit: str | None = None
        self.links: dict[str, str] = {}
        self.problems: list[str] = []

    def add(self, files: list[File], api: Callable[..., str]) -> None:
        """Store them. `api` calls `gh api` as the bot."""
        self.problems, before = [], dict(self.files)
        for file in sorted(files):
            if not NAME.fullmatch(file.name):
                # Not quoted, because this text goes into the pull request.
                self.problems.append("One file has a name that does not follow the rules.")
                continue
            if file.name not in self.files and len(self.files) >= MAX_FILES:
                self.problems.append(f"There are more than {MAX_FILES} files.")
                break
            if file.size > MAX_SIZE:
                self.problems.append(f"`{file.name}` is larger than {MAX_SIZE // 2**20} MB.")
                continue
            content = file.read()
            if not is_real(file.name.rpartition(".")[2], content):
                self.problems.append(f"`{file.name}` is not what its name says.")
                continue
            digest = hashlib.sha256(content).hexdigest()
            try:
                if digest not in self.known:
                    data = {"encoding": "base64", "content": base64.b64encode(content).decode()}
                    self.known[digest] = send(api, "POST", "blobs", data)
            except FactoryError as error:
                self.files.pop(file.name, None)  # the old one no longer shows the change
                self.refused(f"`{file.name}`", error)
                continue
            self.files[file.name] = self.known[digest]
        if self.files != before:
            try:
                self.store(api)
            except FactoryError as error:
                self.files, self.links = {}, {}
                self.refused("The files", error)
        for problem in self.problems:
            github.report(f"Screenshots: {problem}")

    def refused(self, what: str, error: FactoryError) -> None:
        self.problems.append(f"{what} did not get to GitHub.")
        print(github.explain(error), flush=True)  # it can hold any text, so only the log gets it

    def store(self, api: Callable[..., str]) -> None:
        """One commit with all files of the task, on top of the one before the fix."""
        self.links = {}
        if not self.files:
            return
        entries = [
            {"path": name, "mode": "100644", "type": "blob", "sha": blob}
            for name, blob in self.files.items()
        ]
        tree = send(api, "POST", "trees", {"tree": entries})
        parents = [self.commit] if self.commit else []
        commit = {"message": "Screenshots for a pull request", "tree": tree, "parents": parents}
        new = send(api, "POST", "commits", commit)
        if self.commit:
            send(api, "PATCH", f"refs/{self.ref}", {"sha": new})
        else:
            send(api, "POST", "refs", {"ref": f"refs/{self.ref}", "sha": new})
        self.commit = new
        place = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/blob/{new}"
        self.links = {name: f"{place}/{name}" for name in self.files}

    def put_into(self, body: str) -> str:
        """The text of the pull request with this section in it, once."""
        old = re.compile(rf"\s*{re.escape(self.start)}.*?{re.escape(self.end)}", re.DOTALL)
        body = old.sub("", body)
        if not self.links and not self.problems:
            return body
        if self.links:  # An earlier task that has only problems to show is settled by now.
            body = SECTION.sub(lambda old: old[0] if "://" in old[0] else "", body)
        parts = [self.start, "## Screenshots", *self.views()]
        parts += ["\n".join(f"- {problem}" for problem in dict.fromkeys(self.problems))]
        return "\n\n".join([body, *filter(None, parts), self.end])

    def views(self) -> list[str]:
        """One table for each view that has a picture before and after, and the rest one by one."""
        parts, done = [], set()
        for name, link in self.links.items():
            if name in done:
                continue
            stem, _, kind = name.rpartition(".")
            view, _, when = stem.rpartition("-")
            pair = [self.picture(view, side) for side in ("before", "after")]
            if when in ("before", "after") and all(pair):
                done |= set(pair)
                before, after = map(self.show, pair)
                table = f"| Before | After |\n| --- | --- |\n| {before} | {after} |"
                parts.append(f"**{title(view)}**\n\n{table}")
            else:  # GitHub plays a video only on the file's own page.
                shown = f"[Watch the video]({link})" if kind in VIDEOS else self.show(name)
                parts.append(f"**{title(name)}**\n\n{shown}")
        return parts

    def show(self, name: str) -> str:
        return f"![{title(name)}]({self.links[name]}?raw=true)"

    def picture(self, view: str, side: str) -> str | None:
        kinds = ("png", "jpg", "gif", "webp")
        return next((n for k in kinds if (n := f"{view}-{side}.{k}") in self.links), None)


def send(api: Callable[..., str], method: str, path: str, data: dict) -> str:
    """Give GitHub one Git object, and return its name."""
    with tempfile.NamedTemporaryFile("w", suffix=".json") as body:  # too long for a command
        json.dump(data, body)
        body.flush()
        path = f"repos/{os.environ['GITHUB_REPOSITORY']}/git/{path}"
        answer = json.loads(api("-X", method, path, "--input", body.name))
    return answer["sha"] if "sha" in answer else answer["object"]["sha"]


def title(name: str) -> str:
    return name.partition(".")[0].replace("-", " ").capitalize()
