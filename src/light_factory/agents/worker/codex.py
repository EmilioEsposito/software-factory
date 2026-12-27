"""The worker on Codex. platforms/codex.py sends this to OpenAI with each task.

README.md in the folder above says where the rest is, such as the model.
"""

EFFORT = "medium"
WEB_SEARCH = "disabled"

# Functions of platforms/codex.py, because the worker has no token for GitHub there: what each one does,
# and its fields.
GITHUB_TOOLS = {
    "create_pull_request": (
        "Open a draft pull request to `main` from a branch that you pushed.",
        {"branch": "string", "title": "string", "body": "string"},
    ),
    "add_reply_to_pull_request_comment": (
        "Reply to a comment on a line of a pull request.",
        {"pull_request": "integer", "comment": "integer", "body": "string"},
    ),
}

# It can start subagents, which count towards the cost of its session. OpenAI has only this one switch.
# They get no function, so none of them can use the two above.
SUBAGENTS = True
