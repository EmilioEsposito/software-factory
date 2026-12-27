"""The reviewer on Codex. platforms/codex.py sends this to OpenAI with each review.

README.md in the folder above says where the rest is, such as the model.
"""

EFFORT = "medium"
WEB_SEARCH = "disabled"
GITHUB_TOOLS = ("pull_request_review_write", "add_comment_to_pending_review")
SUBAGENTS = False  # As on Claude.
