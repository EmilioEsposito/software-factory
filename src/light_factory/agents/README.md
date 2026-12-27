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
| What the prompt adds on one platform | [prompt_claude.md](worker/prompt_claude.md) and [prompt_codex.md](worker/prompt_codex.md) for the worker, [prompt_claude_gha.md](reviewer/prompt_claude_gha.md) for the reviewer |
| Which MCP servers a repository can turn on for the worker | [mcps.py](worker/mcps.py) |
| What the containers can reach | [network.py](network.py), and `allowed_hosts` in the repository's settings |

A repository chooses the platform and the model of each agent in [its settings](../../../docs/setup.md#settings),
and adds to the prompts with its own `worker.md` and `reviewer.md`. [platforms](../platforms) has the code
that runs an agent, and the list of models.

## What differs between the platforms

An agent should be able to do the same on `claude` and on `codex`. What follows is every difference that we
know of. Whatever is not here should be the same, so a surprise is a mistake: fix it, or add it here with
its reason. [test_parity.py](../../../tests/test_parity.py) compares what the program sends to both.

### Claude and Codex

| | On `claude` | On `codex` | Why |
| --- | --- | --- | --- |
| **Pictures** | The worker sees the screenshots that it saved, through a tool of this program. The reviewer sees none | Both see any picture in their container | Anthropic's own `read` tool would show all of them, but it also takes the `AGENTS.md` beside a file as instructions, even in a stranger's package |
| **Subagents** of the worker | They have all of its tools and its model | They lack the two GitHub tools, which they are told not to use anyway. The worker can choose their model | OpenAI gives a subagent no functions, and has no setting for the model |
| **Repository** | Cloned from GitHub, through a token that stays outside | A copy that the program sends. GitHub cannot be reached | A running container at OpenAI never gets a new token, and one lasts an hour |
| **History** at the start | Short, about 50 commits. The worker is told how to fetch the rest | The newest 500 commits of `main` and the branches of the factory | Anthropic makes the clone. OpenAI takes at most 50 MiB |
| **Work of a worker that is stopped early** | What it had pushed is on GitHub | The same, but the program first asks it for that, with up to 25 cents more. If that fails too, nothing is on GitHub | OpenAI hands over files only when a turn completes |
| **Container** | Ubuntu with Postgres and a browser. We saw 4 processors and 15 GB of memory | Debian without them. We saw 3 processors and 5 GB | Each platform brings its own |
| **`container.sh`** | The worker runs it, and can change the system at any time | The program runs it first. Then only the repository and `/tmp` can be written | Anthropic has no step before the start |
| **Local servers** | Every command reaches them | Only commands outside the sandbox do, which [the prompt](worker/prompt_codex.md) says | Codex puts its commands into a sandbox |
| **Sign-in tests in a browser** | Can work | Fail if they need a certificate of their own, because its list of trusted ones cannot be changed | OpenAI's container |
| **Keys for tests** | The real key goes only into a header | OpenAI does not say if it also goes into the body of a request | OpenAI has no setting for it |
| **Spending limit** | Anthropic stops the agent there | It can cost more, because OpenAI's count can lag behind | OpenAI calls it "best effort" |
| **Container after the end** | Anthropic counts only the time in which the agent works | OpenAI stops it after 20 minutes without work, which can cost up to 12 cents | OpenAI can stop it sooner only by deleting the session |
| **Later look** at a session | In [Anthropic's console](https://platform.claude.com), with a link in the run | In [OpenAI's logs](https://platform.openai.com/logs?api=agents) for 30 days, with a link in the run. Not if the run was cancelled or broke off | OpenAI keeps a session for 30 days at most |

### The reviewer on `claude-gha`

There is no worker, because it runs in the job that can act as both bots, and a worker needs commands. For
the same reason, this reviewer can do less than the other two:

| | On `claude` and `codex` | On `claude-gha` |
| --- | --- | --- |
| **Tools** | Commands, in a container of its own | Three that read and search files in one folder |
| **Network** | npm, PyPI and the allowed hosts, for example for a changelog | None |
| **Repository** | All of it, with its history | Both sides of the change, the diffs, and the packages that the lockfiles add or remove |
| **Review** | Submitted with GitHub's tools | Its answer, which the program checks and submits |
| **Paid** | At the API, up to the limit of the task | From one person's Claude plan. When that is used up, there is no review and the owner decides |
| **Later look** at a session | Yes, as above | Not possible |

### Not tried yet

- The worker's look at its own screenshots on Claude, in a real task. It worked in a small test.
- Handing over the work of a worker that was stopped early, on Codex.
- An agent that the worker on Claude defines itself, in a real task. It worked in a small test.
- Tests that need Postgres, on Codex.
- Whether the log's count of Context7 on Codex includes the calls of subagents. On Claude it does not.
