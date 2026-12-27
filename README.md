# Software factory

It fixes security alerts and production errors in my repositories, and works on the GitHub issues that
I give the label `factory`. A script does the routine updates. For everything else, one AI agent writes
the change and a second one reviews it. Two GitHub bots open, approve and merge the pull requests.

[This page](https://eesposito.com/systems/software-factory) explains the design with pictures.

| Part | Starts | What it does | Who reviews the change |
| --- | --- | --- | --- |
| [Dependency factory](docs/dependency_factory.md) | Every day, on open Dependabot alerts | Raises the version, checks each package against npm or PyPI, and merges when the tests pass. No AI is involved | Nobody. Fixed rules and the tests decide |
| [Factory agent](docs/factory_agent.md) | On a task, from one of the other three or from a person | An AI agent opens a pull request, and the tests run | A second AI agent, and the owner for anything but new versions |
| [A task from an issue](docs/issue_task.md) | When the owner puts the label `factory` on an issue of their own | Gives the agent that issue | The same |
| [Errors from production](docs/logfire_investigate.md) | Twice a day, on errors in Logfire | Gives the agent all open errors, as facts without their text. It decides what to fix first | The same |

## How the workflows fit together

Each box in the middle is a workflow in GitHub Actions. Three of them look for work, and each hands it to
the same one, `factory-adhoc-agent`:

```mermaid
%%{init: {'flowchart': {'nodeSpacing': 20, 'rankSpacing': 45}}}%%
flowchart TB
  alerts([Every day:<br>Dependabot alerts]) --> dependencies[<b>factory-dependencies</b><br>a script, no AI]
  logfire([Twice a day:<br>errors in Logfire]) --> errors[<b>factory-errors</b><br>a script, no AI]
  label([The label factory<br>on an issue]) --> issues[<b>factory-issues</b><br>a script, no AI]
  dependencies -- one upgrade that<br>needs new code --> agent
  errors -- all open errors,<br>as one task --> agent
  issues -- the text of<br>the issue --> agent
  person([A person,<br>by hand]) -- any task --> agent
  agent[<b>factory-adhoc-agent</b><br>one AI writes the change,<br>another AI reviews it]
  dependencies -- routine updates,<br>when the tests pass --> main
  agent --> pull[A pull request]
  pull -- merged by the owner,<br>or by the reviewer if<br>the rules allow it --> main[main, then production]
  agent -- after each run, in a<br>private repository --> screenshots[<b>factory-screenshots</b><br>shows the screenshots<br>in GitHub's phone app]
```

| Workflow | Starts | Passes on |
| --- | --- | --- |
| [factory-dependencies](docs/dependency_factory.md) | Every day at 09:37 UTC, or by hand | At most one upgrade per run to the agent. If a group of updates fails the tests, it starts itself again to try each one alone |
| [factory-errors](docs/logfire_investigate.md) | Every day at 13:00 and 22:30 UTC, or by hand | All open errors as one task. The agent picks what to fix first |
| [factory-issues](docs/issue_task.md) | When the owner puts the label `factory` on an issue of their own | The title and the text of the issue |
| [factory-adhoc-agent](docs/factory_agent.md) | Only when one of these three or a person starts it. It has no schedule | A pull request. [Its own picture](docs/factory_agent.md) shows how the two agents work on it |
| [factory-screenshots](docs/factory_agent.md#screenshots) | After each run of `factory-adhoc-agent`, only in a private repository | Nothing |

- **What the agent gets** is always just a title and a task in words. The other workflows share no files
  or keys with it.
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
    │   ├── worker.md                 how the worker prepares its container and runs the tests
    │   ├── reviewer.md               what those tests cover
    │   └── prepare.sh                what a job needs before it installs packages
    └── workflows
        ├── attach_screenshots.yml    "factory-screenshots", only for a private repository
        ├── dependency_factory.yml    "factory-dependencies"
        ├── factory_agent.yml         "factory-adhoc-agent"
        ├── issue_task.yml            "factory-issues"
        └── logfire_investigate.yml   "factory-errors"
```

The names in quotes are the ones in GitHub's list of workflows, where the prefix keeps them together.

[example](example) has all of these files, and [the setup guide](docs/setup.md) has the steps.

Only the code is shared. Each repository has its own bots, rules and accounts for the agents, with a
monthly limit, so a mistake in one repository cannot spend the money or use the bots of another.

Each workflow runs the code on `main` here. A change reaches every repository with its next run, and
so does reverting it. A repository can stay on an older version by putting its commit after the `@`
in its workflows.

## What is where

| Folder | What is in it |
| --- | --- |
| [src](src) | The programs, one for each part, and the prompts of the two agents |
| [.github/workflows](.github/workflows) | The jobs of each part, with what each job may do |
| [example](example) | What a repository adds. The tests run in there |
| [.claude/skills](.claude/skills) | What a coding agent does [every week](docs/setup.md#7-schedule-the-weekly-skills): learn from the owner's comments, and report. Codex finds them too |
| [docs](docs) | The setup, a guide for each part, and the [roadmap](docs/roadmap.md) |
| [tests](tests) | They need no network and no keys |

| File in `src` | What it does |
| --- | --- |
| [dependency_factory.py](src/dependency_factory.py) | Picks the routine updates, makes them and merges them |
| [factory_agent.py](src/factory_agent.py) | Takes one task from its first message to the merge |
| [report_failure.py](src/report_failure.py) | Tells the owner when a task stopped, also because of a mistake in the settings |
| [issue_task.py](src/issue_task.py) | Gives an issue to the agent, if the owner wrote it |
| [logfire_investigate.py](src/logfire_investigate.py) | Finds the errors for the agent |
| [triage.py](src/triage.py) | Keeps what the agents decided about each error, in an issue |
| [checks.py](src/checks.py) | Decides what an agent may change, and what waits for the owner |
| [lockfiles.py](src/lockfiles.py) | Reads the lockfiles and checks each package against npm or PyPI |
| [agents.py](src/agents.py), [claude.py](src/claude.py), [codex.py](src/codex.py), [claude_gha.py](src/claude_gha.py) | What an agent is on any platform, on Claude Managed Agents, on Codex, and with Claude Code in the job itself |
| [packages.py](src/packages.py) | Unpacks packages for a reviewer that has no commands |
| [screenshots.py](src/screenshots.py) | Puts [what the worker saw before and after](docs/factory_agent.md#screenshots) into the pull request |
| [attach_screenshots.py](src/attach_screenshots.py) | Shows them in GitHub's phone app, too |
| [scorecard.py](src/scorecard.py) | Shows [how well the factory does](docs/scorecard.md), from what GitHub already has |
| [lessons.py](src/lessons.py) | Lists what the owner said that is [not a lesson yet](docs/lessons.md) |
| [risk.py](src/risk.py) | Compares an AI's [risk ratings](docs/risk.md) with what happened, to learn which changes could merge alone |
| [read_keys.py](src/read_keys.py) | Reads the keys for the worker's tests from 1Password |
| [github.py](src/github.py), [settings.py](src/settings.py) | What all of them do with GitHub, and with the settings |

## Working on it

```bash
uv run pytest -n auto
uv run ruff check
uv run ruff format --check
```

[AGENTS.md](AGENTS.md) has the rules for a change. [The roadmap](docs/roadmap.md) has what may come next, and
what stays out.
