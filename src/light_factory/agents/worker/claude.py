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

# What a function of platforms/claude.py does, and its fields. It takes the place of "read" for pictures.
OWN_TOOLS = {
    "view_screenshot": (
        "Look at a PNG picture that you saved in the folder for screenshots. No other tool shows you one.",
        {"name": "string"},
    ),
}

GITHUB_TOOLS = ("create_pull_request", "add_reply_to_pull_request_comment")

# It can start copies of itself, and agents that it defines with a name and instructions of their own.
# Both get its tools and its container and nothing more, and their cost counts towards the session's
# limit. A workflow stays off, because it can have far more agents. To take this back, use None.
# Anthropic keeps what an update leaves out.
SUBAGENTS = {
    "type": "multiagent_20261001",
    "subagents": {
        "type": "enabled",
        "inline_agents": {"type": "enabled"},
        "predefined_agents": [{"type": "self"}],
    },
    "workflows": {"type": "disabled"},
    "advisor": {"type": "disabled"},
}
