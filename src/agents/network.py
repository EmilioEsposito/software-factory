"""What the container of an agent can reach, on Claude and on Codex. Everything else is blocked."""

from helpers.settings import SETTINGS

REGISTRIES = ("registry.npmjs.org", "pypi.org", "files.pythonhosted.org")


def hosts_for(kind: str) -> list[str]:
    """What an agent can reach besides the registries. Only the worker reaches the keys' hosts."""
    hosts = list(SETTINGS.agents.allowed_hosts)
    if kind == "worker":
        hosts += [host for some in SETTINGS.agents.worker_keys.values() for host in some]
    return list(dict.fromkeys(hosts))
