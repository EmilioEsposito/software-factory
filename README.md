# Software factory

It fixes security alerts and production errors in my repositories, and works on the GitHub issues that
I give the label `factory`. It has two parts:

| | [Dark factory](src/dark_factory) | [Light factory](src/light_factory) |
| --- | --- | --- |
| What it does | Routine updates of packages | Everything that needs new code: bigger upgrades, production errors and issues |
| Who writes the change | A script. **No AI is involved** | An AI agent, the worker |
| Who reviews it | Nobody. Fixed rules and the tests decide | A second AI agent, the reviewer. Then I read it |
| Who merges it | The script | I do. [A switch](docs/factory_agent.md#what-waits-for-the-owner) can let approved upgrades merge without me, and it is off |
| Its main program | [update_dependencies.py](src/dark_factory/update_dependencies.py) | [agent_task.py](src/light_factory/agent_task.py) |
| Guide | [Routine updates](docs/dependency_factory.md) | [The two agents](docs/factory_agent.md) |

[This page](https://eesposito.com/systems/software-factory) explains the design with pictures, in the same
words.

## How the workflows fit together

<img src="docs/workflows.svg" width="480" alt="Triggers: a person, an issue, an error in production or a security alert. factory-dependencies sorts the alerts and merges the routine updates in the dark factory, without AI. The others, and upgrades that need new code, go to the light factory, where factory-agent-task ends with a pull request for the owner. The table below says the same.">

| Workflow | Starts | Passes on |
| --- | --- | --- |
| [factory-dependencies](docs/dependency_factory.md) | Every day at 09:37 UTC, or by hand | At most one upgrade per run to the agent. If a group of updates fails the tests, it starts itself again to try each one alone |
| [factory-errors](docs/logfire_investigate.md) | Every day at 13:00 and 22:30 UTC, or by hand | As one task, only the errors that the issue "Errors from production" does not call settled. If there are none, it starts no agent. The agent picks what to fix first |
| [factory-issues](docs/issue_task.md) | When the owner puts the label `factory` on an issue of their own, or [comments `retry`](docs/needs_help.md) where the factory needs help | The title and the text of the issue, or the stuck task with the owner's words |
| [factory-agent-task](docs/factory_agent.md) | Only when one of these three or a person starts it. It has no schedule | A pull request, with [screenshots](docs/factory_agent.md#screenshots) of a visible change. [Its own picture](docs/factory_agent.md) shows how the two agents work on it |

- **What the agent gets** is always just a title and a task in words. The other workflows share no files
  or keys with it.
- **An issue is the memory for errors.** Logfire shows the same errors for days, also those that are
  fixed. So `factory-errors` first reads the issue "Errors from production", leaves out what is settled,
  and notes there what it hands over. When that task ends, a program in `factory-agent-task` writes the
  agent's decision on each error into the issue. A settled error is handed over again only
  [if it comes back](docs/logfire_investigate.md#what-it-decides).
- **What waits for the owner is assigned to them.** That is a pull request, or an issue "Factory needs
  help: …" if there is none. A comment that starts with `retry` sends it back to the agents, also from a
  phone. The issue closes itself once it is settled. [More about it](docs/needs_help.md).
- **One task at a time.** Tasks from an issue or a person wait in line. The two scheduled workflows hand
  over nothing while the agent is busy or has 5 pull requests open, and look again at their next run.
- **The times** are the ones in [the example](example/.github/workflows), and each repository can change
  them. GitHub can start a scheduled run hours late.
- **Two weekly jobs** are no workflows. [A scheduled coding agent](docs/setup.md#7-schedule-the-weekly-skills)
  learns from the owner's comments and reports how the factory did.

## How a repository uses it

The code is here. A repository has its settings, and short workflows that call the ones here:

```text
your repository
└── .github
    ├── CODEOWNERS                    which files the bots may change without you
    ├── software-factory
    │   ├── settings.toml             what the factory has to know about the repository
    │   ├── container.sh              what the worker's container needs to run the apps
    │   ├── worker.md                 how the worker runs the apps and the tests
    │   ├── reviewer.md               what those tests cover
    │   └── prepare.sh                what a job needs before it installs packages
    └── workflows
        ├── factory-dependencies.yml   "factory-dependencies"
        ├── factory-agent-task.yml     "factory-agent-task"
        ├── factory-issues.yml         "factory-issues"
        └── factory-errors.yml         "factory-errors"
```

The names in quotes are the ones in GitHub's list of workflows, where the prefix keeps them together.

[example](example) has all of these files, and [the setup guide](docs/setup.md) has the steps.

Only the code is shared. Each repository has its own bots, rules and accounts for the agents, with a
monthly limit, so a mistake in one repository cannot spend the money or use the bots of another.

Each workflow runs the code on `main` here. A change reaches every repository with its next run, and
so does reverting it. A repository can stay on an older version by putting its commit after the `@`
in its workflows.

Every run ends with a job that is named after [what happened](docs/runs.md), also in GitHub's phone app.

## What is where

```text
src
├── triggers                      WHAT FINDS WORK, NO AI
│   ├── dependencies.py           factory-dependencies: Dependabot's security alerts
│   ├── errors.py                 factory-errors: new errors in production
│   ├── errors_follow.py          its next job: waits for what the agent decides
│   └── issues.py                 factory-issues: a label or a comment of the owner
│
├── dark_factory                  A SCRIPT, NO AI
│   └── update_dependencies.py    the next jobs of factory-dependencies: update, test and merge
│
├── light_factory                 AI AGENTS, AND A PERSON READS THE CHANGE
│   ├── agent_task.py             factory-agent-task: takes one task from its first message to the merge
│   ├── attach_screenshots.py     the last steps of factory-agent-task
│   ├── report_failure.py
│   ├── checks.py                 what an agent may change, and what waits for the owner
│   ├── agents                    what each agent is told and may use, on Claude and on Codex
│   ├── platforms                 how Claude, Codex and claude-gha run an agent
│   └── helpers                   the bots, screenshots, packages, and keys from 1Password
│
├── weekly                        how both factories did, and what to learn from it
└── shared                        what both factories use
    ├── lockfiles.py              the rules for a package: checks each one against npm or PyPI
    └── ...                       GitHub, the settings, and the issues for the owner
```

- **A trigger** finds work and hands it on. The alerts go two ways: a routine update to the dark factory, and
  an upgrade that needs new code to the light one. A person can also start a task by hand.
- **The dark factory** is one program and `shared/lockfiles.py`, which checks the updates of the agents, too.
  It follows the plan of `triggers/dependencies.py`: `resolve` raises the versions, and `land` tests and merges.
  A test makes sure that it uses nothing from the light factory.
- **[The agents](src/light_factory/agents)** have an overview with the prompt, tools and subagents of each one.
  Anthropic's console shows a copy, which each run overwrites.

Around the code:

| Folder | What is in it |
| --- | --- |
| [.github/workflows](.github/workflows) | The jobs of each part, with what each job may do |
| [example](example) | What a repository adds. The tests run in there |
| [.claude/skills](.claude/skills) | What a coding agent does [every week](docs/setup.md#7-schedule-the-weekly-skills): learn from the owner's comments, and report. Codex finds them too |
| [docs](docs) | The setup, a guide for each part, [how well it does](docs/scorecard.md), and the [roadmap](docs/roadmap.md) |
| [tests](tests) | They need no network and no keys |

## Working on it

```bash
uv run pytest -n auto
uv run ruff check
uv run ruff format --check
```

[AGENTS.md](AGENTS.md) has the rules for a change. [The roadmap](docs/roadmap.md) has what may come next, and
what stays out.
