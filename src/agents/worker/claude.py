"""The worker on Claude Managed Agents.

platforms/claude.py sends this to Anthropic before each task, so a change in Anthropic's console does
not last. README.md in the folder above says where the rest is, such as the model.
"""

NAME = "software-factory"  # in Anthropic's console
EFFORT = "medium"

# All that it can use in its container, and whether Anthropic checks each call and can refuse it
# ("auto"). What is not here is off, such as web search and web fetch. "read" is off, too, because it
# also takes the AGENTS.md beside a file as instructions, even in a package that a stranger wrote.
TOOLS = {
    "glob": "always_allow",
    "grep": "always_allow",
    "write": "auto",
    "edit": "auto",
    "bash": "auto",
}

GITHUB_TOOLS = ("create_pull_request", "add_reply_to_pull_request_comment")

# It can start copies of itself, for example to look into several errors at once. A copy has
# the same instructions, tools and container, and its cost counts towards the session's limit. The
# worker cannot make up an agent of another kind, or start a workflow, which can have far more agents.
# To take this back, use None. Anthropic keeps what an update leaves out.
SUBAGENTS = {
    "type": "multiagent_20261001",
    "subagents": {
        "type": "enabled",
        "inline_agents": {"type": "disabled"},
        "predefined_agents": [{"type": "self"}],
    },
    "workflows": {"type": "disabled"},
    "advisor": {"type": "disabled"},
}
