"""Put what the worker saw, before and after its change, into the pull request.

The worker saves pictures and short videos in its container, and its platform hands them over. This
program uploads them to GitHub as the worker's bot, because the worker itself cannot. They only help
the owner to decide, so no problem with them ever stops a task.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import NamedTuple

import github
from settings import FactoryError

FOLDER = "screenshots"  # inside the folder that the platform publishes
MAX_FILES = 12  # for one task
MAX_SIZE = 10 * 2**20  # what GitHub takes for a picture, and for a video on its free plan
VIDEOS = ("mp4", "webm")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\.(png|jpg|gif|webp|mp4|webm)")
# GitHub has no page about this address. Its own `gh pr create --attach` uses it.
UPLOADS = "https://uploads.github.com/user-attachments/assets"
LINK = re.compile(r"https://github\.com/user-attachments/(assets|files)/[\w./-]+")
KINDS = {"jpg": "image/jpeg", "mp4": "video/mp4", "webm": "video/webm"}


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


def upload(name: str, content: bytes, token: str) -> str:
    """Give GitHub one file, and return its address. Who can read the repository can see it."""
    kind = name.rpartition(".")[2]
    query = {
        "name": name,
        "content_type": KINDS.get(kind, f"image/{kind}"),
        "repository_id": os.environ["GITHUB_REPOSITORY_ID"],
    }
    request = urllib.request.Request(
        f"{UPLOADS}?{urllib.parse.urlencode(query)}",
        data=content,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/octet-stream",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            link = json.load(response).get("url")
    except urllib.error.HTTPError as error:
        raise FactoryError(f"GitHub answered {error.code}") from error
    except (OSError, ValueError, AttributeError) as error:
        raise FactoryError(f"GitHub gave no answer ({type(error).__name__})") from error
    if not isinstance(link, str) or not LINK.fullmatch(link):
        raise FactoryError("GitHub's answer has no address")
    return link


class Screenshots:
    """Those of one task. After a fix, a file with the same name replaces the one before it."""

    def __init__(self, task: str):
        self.start, self.end = f"<!-- screenshots {task} -->", f"<!-- end screenshots {task} -->"
        self.links: dict[str, str] = {}
        self.uploaded: dict[str, str] = {}  # by what is in the file
        self.problems: list[str] = []

    def add(self, files: list[File], token: Callable[[], str]) -> None:
        self.problems, key = [], None
        for file in sorted(files):
            if not NAME.fullmatch(file.name):
                # Not quoted, because this text goes into the pull request.
                self.problems.append("One file has a name that does not follow the rules.")
                continue
            if file.name not in self.links and len(self.links) >= MAX_FILES:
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
            if digest not in self.uploaded:
                key = key or token()
                try:
                    self.uploaded[digest] = upload(file.name, content, key)
                except FactoryError as error:
                    self.links.pop(file.name, None)  # the old one no longer shows the change
                    self.problems.append(f"`{file.name}` did not get to GitHub: {error}.")
                    continue
            self.links[file.name] = self.uploaded[digest]
        for problem in self.problems:
            github.report(f"Screenshots: {problem}")

    def put_into(self, body: str) -> str:
        """The text of the pull request with this section in it, once."""
        old = re.compile(rf"\s*{re.escape(self.start)}.*?{re.escape(self.end)}", re.DOTALL)
        body = old.sub("", body)
        if not self.links and not self.problems:
            return body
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
                before, after = (f"![{title(n)}]({self.links[n]})" for n in pair)
                table = f"| Before | After |\n| --- | --- |\n| {before} | {after} |"
                parts.append(f"**{title(view)}**\n\n{table}")
            else:  # GitHub shows a player for a video only if its address stands alone.
                shown = link if kind in VIDEOS else f"![{title(name)}]({link})"
                parts.append(f"**{title(name)}**\n\n{shown}")
        return parts

    def picture(self, view: str, side: str) -> str | None:
        kinds = ("png", "jpg", "gif", "webp")
        return next((n for k in kinds if (n := f"{view}-{side}.{k}") in self.links), None)


def title(name: str) -> str:
    return name.partition(".")[0].replace("-", " ").capitalize()
