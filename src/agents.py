"""The two AI agents, on any platform: what each one is told, and who it is on GitHub."""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

import github
from settings import FOLDER, SETTINGS, FactoryError

DONE = "done"  # what a platform says when an agent did its part and stopped


def instructions(kind: str, repo: str) -> str:
    """The prompt for the worker or the reviewer, with what the repository adds to it.

    That is a file with the same name beside its settings. The worker's says how to prepare the
    container and how to run the tests, and the reviewer's says what else those tests cover.
    """
    hosts = ["npm", "PyPI", *SETTINGS.agents.allowed_hosts]
    parts = {
        "{{name}}": repo.split("/")[1],  # its folder in the container has this name
        "{{hosts}}": f"{', '.join(hosts[:-1])} and {hosts[-1]}",
        "{{added}}": (FOLDER / f"{kind}.md").read_text().strip(),
    }
    text = Path(__file__).with_name("prompts").joinpath(f"{kind}.md").read_text()
    for place, part in parts.items():
        text = text.replace(place, part)
    return text


class Bot:
    """One of our two GitHub Apps. Its key stays here, and only tokens that last an hour leave."""

    def __init__(self, repo: str, client_id: str, key: str):
        self.repo, self.client_id, self.key = repo, client_id, key
        installation = self.ask(f"repos/{repo}/installation")
        self.name = f"{installation['app_slug']}[bot]"
        self.tokens = f"app/installations/{installation['id']}/access_tokens"

    def token(self, **permissions: str) -> str:
        """A token for this repository, with these permissions or else with all that the App has."""
        body = {"repositories": [self.repo.split("/")[1]]}
        if permissions:
            body["permissions"] = permissions
        token = self.ask(self.tokens, body)["token"]
        print(f"::add-mask::{token}", flush=True)  # so that no log can show it
        return token

    def ask(self, path: str, body: dict | None = None) -> dict:
        import jwt

        def answer():
            now = int(time.time())
            proof = {"iss": self.client_id, "iat": now - 60, "exp": now + 540}
            request = urllib.request.Request(
                f"https://api.github.com/{path}",
                data=json.dumps(body).encode() if body else None,
                headers={"Authorization": f"Bearer {jwt.encode(proof, self.key, 'RS256')}"},
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return json.load(response)
            except OSError as error:
                raise FactoryError(f"GitHub gave the bot no token: {error}") from error

        return github.wait_for(answer, minutes=2)
