# The agents

Each folder is one AI agent. Everything it is told and may use is in there, so change it here and not in
Anthropic's console, where the next run overwrites it.

| Agent | Its job | Its prompt | On `claude` | On `codex` | On `claude-gha` |
| --- | --- | --- | --- | --- | --- |
| Worker | Writes the change | [prompt.md](worker/prompt.md) | [claude.py](worker/claude.py) | [codex.py](worker/codex.py) | Cannot run there |
| Reviewer | Judges the change | [prompt.md](reviewer/prompt.md) | [claude.py](reviewer/claude.py) | [codex.py](reviewer/codex.py) | [claude_gha.py](reviewer/claude_gha.py) |
| Risk rater | Rates old changes, only [to learn from them](../../../docs/risk.md) | [prompt.md](risk_rater/prompt.md) | | | |

The file for a platform has the agent's effort, tools and subagents. The files of one agent use the same
names, so that you can compare them. The risk rater has none, because
[a weekly skill](../../../.claude/skills/weekly-report/SKILL.md) starts it.

The rest is there only once:

| What | Where |
| --- | --- |
| What the prompt adds with keys for tests, or with Context7 | [prompt_keys.md](worker/prompt_keys.md), [prompt_context7.md](worker/prompt_context7.md) |
| What the prompt adds on one platform | [prompt_codex.md](worker/prompt_codex.md) for the worker, [prompt_claude_gha.md](reviewer/prompt_claude_gha.md) for the reviewer |
| Which MCP servers a repository can turn on for the worker | [mcps.py](worker/mcps.py) |
| What the containers can reach | [network.py](network.py), and `allowed_hosts` in the repository's settings |

A repository chooses the platform and the model of each agent in [its settings](../../../docs/setup.md#settings),
and adds to the prompts with its own `worker.md` and `reviewer.md`. [platforms](../platforms) has the code
that runs an agent, and the list of models.
