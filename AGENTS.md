# Repository guide

The [README](README.md) says what this is and where each part lives. These are the rules that the
code cannot show, for people and for coding agents.

## Boundaries

- This repository is public, and some that use it are not. Keep out secrets, personal data, and
  anything about a private repository. Tests and examples use invented names.
- Nothing in the code, the prompts or the workflows may name a repository that uses the factory, its
  folders or its services. That belongs in its settings.
- **A merge to `main` is live.** The repositories that use this run `main`, with the keys of their
  bots, from their next run on. There is no version to raise there.
- Their workflows and settings have to fit the code at every moment, or nothing runs there. A new
  required input, secret, permission or setting, or a renamed one, breaks them. So first accept both
  the old and the new form here, then change each repository, and then remove the old form. Prepare
  all of these pull requests together, and link them.
- If a change breaks something, revert it on `main` first and look for the cause afterwards.
- Never rewrite the history of `main`, because a repository may still name one of its commits.
- The tests are the only review that a routine update gets. Loosening a check in `src/light_factory/checks.py` or
  `src/shared/lockfiles.py`, or giving a job another permission or secret, needs the owner's yes first.
- Only the owner reacts with 👍 or 👎 to a pull request of the factory or to its comments. A coding agent
  often acts on GitHub with the owner's account, so it must never react there. Nor may it comment `retry`
  on an issue "Factory needs help: …" unless the owner asked for that, because it starts an agent.
- Editing a file in `src/light_factory/agents`, also a prompt, changes what the agents do. Treat it as a change to the code.

## Plans

- [docs/roadmap.md](docs/roadmap.md) says what may come next. Update it in the change that finishes,
  adds or drops an item.
- What the factory does again and again belongs in this repository, as a program, a workflow or a skill in
  `.claude/skills`, so that a fork gets it too. A scheduled task elsewhere only names the skill, the
  repositories and a folder. A monitor for a few days may live outside.
- A plan or decision that was written elsewhere, such as in a Claude project, gets a summary and a link
  in this repository. Someone who has only the code has to be able to find it.

## Understandable from above

The owner steers at a high level and rarely reads the code line by line. So the folders, the names and
the main diagrams should be enough to see what the system does and where each part of it is.

- Call a thing by the same name in the code, the docs and the diagrams.
- Things that belong together one to one, such as a workflow and the script it runs, share a name. Where it
  reads naturally, prefer a common prefix or suffix for peers, so that they also sort together.
- If your change makes a name, a folder or a diagram misleading, correct that in the same change. Propose
  a larger reorganization on its own, and so any new name for something that other repositories use.
- When the structure changes, show it before and after in the pull request.

This describes the result. How to get there is your judgment.

## Workflows

- A job that runs a package manager gets no secret and no permission to write. A package can run
  code while it is installed.
- The jobs that hold a key check out this repository at the commit that the run started with
  (`job.workflow_sha`), so all jobs of a run use the same code, also when `main` moves.
- Pass values through `env`, never with `${{ }}` inside `run`, where a value could be a command.
- Name each action by its full commit. Some repositories refuse to run anything else.
- `example` has to keep working with the shared workflows. The tests compare the two.

## Code

- `src/triggers` finds work, `src/dark_factory` updates packages without AI, `src/light_factory`
  runs the agents, and `src/shared` has what they all use. The triggers and the dark factory use no AI and may
  import nothing from the light one. They only start its workflow.
- A workflow, a skill or a person starts each program by its path. So a program adds `src` to `sys.path` before
  it imports from the other folders.
- The programs run on the Python version of the repository that uses them, now 3.13 or 3.14.
- Only the job for the agents installs packages. `attach_screenshots.py`, `update_dependencies.py`,
  `dependencies.py`, `issues.py`, `errors.py`, `errors_follow.py` and `report_failure.py` have to work with the standard library
  alone, with all that they import.
- `report_failure.py` and `src/shared/needs_help.py` also have to work when the settings are wrong, because they tell the owner so.
- `src/light_factory/helpers/read_keys.py` runs as a process of its own with its own lockfile, so that the packages of
  1Password stay out of the program that can act as the bots. Update it with
  `uv lock --script src/light_factory/helpers/read_keys.py --upgrade`.
- Each platform has a file in `src/light_factory/platforms`, which is the only code that knows it. A new one
  gets another file, with a class that fits `Platform` in `common.py` there, one line in `PLATFORMS` in
  `agent_task.py`, and a file in the folder of each agent that can run there.
- What an agent may use on a platform belongs in its folder in `src/light_factory/agents`, not in `platforms`.
  The files of one agent use the same names, so that a difference between the platforms is easy to see.
- An agent should be able to do the same on Claude and on Codex, because the owner expects of one what the other
  can do. So a change to one covers the other too, or adds the difference and its reason to
  [the list](src/light_factory/agents/README.md#what-differs-between-the-platforms), and the pull request says so.
- A setting is required and has no default. A missing name stops the run, so that nothing is skipped
  without a word.

## Checking a change

```bash
uv run pytest -n auto
uv run ruff check
uv run ruff format --check
```

The tests cannot show that GitHub accepts a workflow, or what an agent does with a new prompt. Before
you merge such a change, let one repository's workflow name its commit, and look at that run.

If such a run only tests the machinery, start it on a small model, because the usual one costs many times
as much: `-f model=claude/claude-haiku-5-5` or `-f model=codex/gpt-6-luna`, whichever platform the test is
about. Give it a task that names each command, and let it end with `Nothing to do:` if no pull request is
needed. Use the usual model when the question is what an agent makes of a prompt.
[More about it](docs/factory_agent.md#another-model-for-one-run).
