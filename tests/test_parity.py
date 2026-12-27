"""An agent can do the same on Claude and on Codex, or src/light_factory/agents/README.md says what differs.

These tests see what the program asks for. They cannot see what a platform does by itself, such as what
is in its container.
"""

import re
from pathlib import Path

import pytest

from light_factory.agents.reviewer import claude as reviewer_on_claude
from light_factory.agents.reviewer import codex as reviewer_on_codex
from light_factory.agents.worker import claude as worker_on_claude
from light_factory.agents.worker import codex as worker_on_codex
from light_factory.platforms import claude, codex
from shared.settings import SETTINGS

LIST = Path(__file__).parents[1] / "src/light_factory/agents/README.md"
HELP = "Do the same on the other platform, or add the difference and its reason to src/light_factory/agents/README.md"
# What each file of an agent says, besides what both have to say.
ONLY_ON = {
    "claude": {"NAME", "TOOLS", "OWN_TOOLS"},  # Codex brings its tools, with no choice between them
    "codex": {"WEB_SEARCH"},  # on Claude, a tool that TOOLS does not name is off
}


def listed() -> set[str]:
    """The names in the table for Claude and Codex."""
    table = LIST.read_text().split("### Claude and Codex")[1].split("\n### ")[0]
    return set(re.findall(r"^\| \*\*(.+?)\*\*", table, re.MULTILINE))


def on_claude(kind: str) -> dict:
    agent = claude.definition(kind, "o/r", "m")
    network = claude.environment(kind)["config"]["networking"]
    own, *others = agent["tools"]
    servers = [tools for tools in others if tools["type"] == "mcp_toolset"]
    functions = [tool["name"] for tool in others if tool["type"] == "custom"]
    names = {
        tools["mcp_server_name"]: {tool["name"] for tool in tools["configs"]} for tools in servers
    }
    tools = {tool["name"] for tool in own["configs"]}
    return {
        "GitHub tools": names.pop("github"),
        "MCP servers": names,
        "Web": bool(tools & {"web_search", "web_fetch"}),
        "Pictures": functions,
        "Can start subagents": bool(agent["multiagent"]),
        "Effort": agent["model"]["effort"],
        "Hosts": set(network["allowed_hosts"]),
        "Keys for tests": claude.hidden("KEY", "k"),
        "Minutes": claude.MAX_MINUTES,
        "Roles": claude.Agent.ROLES,
        "Hides keys": claude.Agent.HIDES_KEYS,
        "MCPs to choose from": claude.Agent.MCPS,
    }


def on_codex(kind: str) -> dict:
    agent = codex.definition(kind, "o/r", "m")
    network = codex.environment(kind, "o/r", "c", "f")["network"]
    servers = {
        tool["server_label"]: set(tool["allowed_tools"])
        for tool in agent["tools"]
        if tool["type"] == "mcp"
    }
    functions = {tool["name"] for tool in agent["tools"] if tool["type"] == "function"}
    (web,) = [tool["mode"] for tool in agent["tools"] if tool["type"] == "web_search"]
    return {
        "GitHub tools": functions | servers.pop("github", set()),
        "MCP servers": servers,
        "Web": web != "disabled",
        "Pictures": ["view_image"],  # which Codex always has
        "Can start subagents": agent["multi_agent"]["enabled"],
        "Effort": agent["reasoning"]["effort"],
        "Hosts": set(network["allowed_domains"]),
        "Keys for tests": codex.hidden("KEY", "k"),
        "Minutes": codex.MAX_MINUTES,
        "Roles": codex.Agent.ROLES,
        "Hides keys": codex.Agent.HIDES_KEYS,
        "MCPs to choose from": codex.Agent.MCPS,
    }


@pytest.fixture(autouse=True)
def everything_on(monkeypatch):
    monkeypatch.setattr(SETTINGS.agents, "worker_mcps", ["context7"])
    monkeypatch.setattr(SETTINGS.agents, "worker_keys", {"KEY": ["api.example.com"]})


@pytest.mark.parametrize("kind", ["worker", "reviewer"])
def test_each_difference_is_in_the_list(kind):
    here, there = on_claude(kind), on_codex(kind)
    differ = {name for name in here if here[name] != there[name]}
    assert differ <= listed(), HELP
    # The other way round: what no longer differs should not stay there.
    assert listed() & here.keys() == differ


@pytest.mark.parametrize(
    "here, there",
    [(worker_on_claude, worker_on_codex), (reviewer_on_claude, reviewer_on_codex)],
)
def test_the_files_of_an_agent_have_the_same_names(here, there):
    names = [{name for name in vars(module) if name.isupper()} for module in (here, there)]
    assert names[0] - names[1] == ONLY_ON["claude"], HELP
    assert names[1] - names[0] == ONLY_ON["codex"], HELP


def test_a_new_part_of_a_request_gets_compared():
    """Something new that only one platform gets would otherwise pass the first test."""
    add = "Compare it in on_claude() and on_codex(), and then add it here"
    agent, place = claude.definition("worker", "o/r", "m"), claude.environment("worker")
    known = {"name", "model", "system", "mcp_servers", "tools", "multiagent"}
    assert agent.keys() == known, add
    assert place["config"].keys() == {"type", "networking"}, add
    agent, place = (
        codex.definition("worker", "o/r", "m"),
        codex.environment("worker", "o/r", "c", "f"),
    )
    known = {"model", "reasoning", "instructions", "tools", "multi_agent"}
    assert agent.keys() == known, add
    assert place.keys() == {"type", "network", "files", "setup_commands"}, add
