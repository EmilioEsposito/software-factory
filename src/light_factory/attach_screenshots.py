#!/usr/bin/env python3
"""Show the screenshots of a finished task as attachments of GitHub, so that its phone app shows them.

The app cannot load a file from a private repository. An attachment gets a signed link, but GitHub
refuses it from the bots. The token of a workflow may attach files since the preview of pull request
artifacts (github.com/github/gh-pr-artifact): it asks for a permit for each file. That token needs write
access, so this has a job of its own, away from the agents.

The files in the repository stay, and the pull request keeps showing them if this fails.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import tempfile
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # for the other folders

from shared import github
from shared.settings import FactoryError

TYPES = {"jpg": "image/jpeg", "mp4": "video/mp4", "webm": "video/webm"}
ATTACHMENT = re.compile(r"https://github\.com/user-attachments/assets/[\w-]+")
MAX_SIZE = 10 * 2**20  # GitHub's own limit for a picture


def read(path: str):
    return json.loads(github.run("gh", "api", path))


def post(path: str, content: bytes, *more: str) -> dict:
    with tempfile.NamedTemporaryFile() as body:
        body.write(content)
        body.flush()
        return json.loads(github.run("gh", "api", "-X", "POST", path, "--input", body.name, *more))


def attach(repository: str, pull: int, name: str, content: bytes) -> str:
    """Upload one file for one pull request, and return its address."""
    kind = name.rpartition(".")[2]
    about = {"name": name, "content_type": TYPES.get(kind, f"image/{kind}")}
    path = f"repositories/{repository}/pulls/{pull}/artifacts/attachment-uploads"
    permit = post(path, json.dumps({**about, "size": len(content)}).encode())["upload_token"]
    query = urllib.parse.urlencode({**about, "repository_id": repository, "upload_token": permit})
    path = f"https://uploads.github.com/user-attachments/assets?{query}"
    link = post(path, content, "-H", "Content-Type: application/octet-stream")["url"]
    if not ATTACHMENT.fullmatch(link):
        raise FactoryError("GitHub's answer has no address of an attachment")
    return link


def swap(body: str, old: str, new: str) -> str:
    """GitHub plays a video if the address of its attachment stands alone."""
    return body.replace(f"[Watch the video]({old})", new).replace(f"({old}?raw=true)", f"({new})")


def show(repo: str, repository: str, ref: dict) -> None:
    """Attach the files of one task to the pull request that shows them."""
    task, commit = ref["ref"].rpartition("/")[2], ref["object"]["sha"]
    pulls = read(f"repos/{repo}/pulls?state=all&sort=updated&direction=desc&per_page=50")
    mark = f"<!-- screenshots {task} -->"
    pull = next((p for p in pulls if mark in (p["body"] or "")), None)
    if not pull:
        return github.report(f"No pull request shows the screenshots of {task}.")
    links = {}
    for file in read(f"repos/{repo}/git/trees/{commit}")["tree"]:
        old = f"{os.environ['GITHUB_SERVER_URL']}/{repo}/blob/{commit}/{file['path']}"
        if old in pull["body"] and file["size"] <= MAX_SIZE:
            content = read(f"repos/{repo}/git/blobs/{file['sha']}")["content"]
            links[old] = attach(repository, pull["number"], file["path"], base64.b64decode(content))
    # Somebody can have changed the text during the uploads.
    path = f"repos/{repo}/pulls/{pull['number']}"
    body = read(path)["body"] or ""
    for old, new in links.items():
        body = swap(body, old, new)
    if links:
        github.run("gh", "api", "-X", "PATCH", path, "-f", f"body={body}")
    github.report(f"{pull['html_url']} shows {len(links)} files as attachments.")


def main() -> None:
    repo, repository = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_REPOSITORY_ID"]
    # One for each try of that run
    for ref in read(f"repos/{repo}/git/matching-refs/screenshots/{int(os.environ['RUN'])}-"):
        show(repo, repository, ref)


if __name__ == "__main__":
    main()
