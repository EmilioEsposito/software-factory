"""The reviewer on Claude Managed Agents.

platforms/claude.py sends this to Anthropic before each review, so a change in Anthropic's console
does not last. README.md in the folder above says where the rest is, such as the model.
"""

NAME = "software-factory-reviewer"  # in Anthropic's console
EFFORT = "medium"

# The same as the worker's, and for the same reasons.
TOOLS = {
    "glob": "always_allow",
    "grep": "always_allow",
    "write": "auto",
    "edit": "auto",
    "bash": "auto",
}

OWN_TOOLS = {}  # The prompt tells it that it cannot open the screenshots.
GITHUB_TOOLS = ("pull_request_review_write", "add_comment_to_pending_review")

SUBAGENTS = None  # A review is one judgment about one change, so it has nothing to divide.
