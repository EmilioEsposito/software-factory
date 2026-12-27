"""The reviewer on claude-gha, which is Claude Code in the job on GitHub Actions.

platforms/claude_gha.py starts it with this. README.md in the folder above says where the rest is, such
as the model. There is no worker here, because a worker needs commands.
"""

EFFORT = "medium"

# No commands and no web, because this job can act as both bots. Its answer is the review, so it needs
# no tools of GitHub.
TOOLS = ("Read", "Grep", "Glob")
