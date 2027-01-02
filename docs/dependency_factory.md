# Dependency factory

[This workflow](../.github/workflows/factory-dependencies.yml) fixes the routine Dependabot alerts of
a repository every 4 hours: it opens a pull request as a bot, merges it when the tests pass, and that
deploys it. Nobody reviews the change. That is safe only for updates that the tests can judge, so
everything else goes to an agent or to the owner, as [below](#what-happens-to-the-rest).

It is a script, with no AI model. When an update needs a code change, it asks the
[factory agent](factory_agent.md), whose changes get a review by a second agent. The agents have a
switch of their own. While that is off, those updates are left to a person.

## What it lands

| Rule | Reason |
| --- | --- |
| The fix is in the same major version. For npm, `0.x` versions must keep the second number too | An override replaces the range a consumer asked for, so a larger step can break it |
| For npm, an app from `tested_apps` in the settings uses the package | The tests say nothing about a package that only another app uses |
| Every new version is at least 3 days old, by the registry's date | Malicious releases are usually found and removed within days |
| Every new or changed package has the hash that npm or PyPI lists for that version, and every line of the npm lockfile is in a form that pnpm writes | A lockfile can keep a version number and point at other code |
| In the npm lockfile, each package keeps its dependencies in their major versions, or gets what npm or one of our overrides asks for. It supports the systems that npm says it does | The lockfile also decides which copy of a package loads where. A real package in the wrong place, or one that pnpm skips, can move an app to another major version |
| If a Linux server can install a Python package from a wheel today, the new version has wheels for it too, and the lockfile lists all of those | Without one, uv builds the package from source, with build tools that no lockfile names |
| No new dependency, and nothing moves to another major version or back to an older one | These are how a bad release, or an old vulnerability, gets in |
| No vulnerable version is left in the lockfile | A resolver can keep an old copy for one Python version, which looks fixed and is not |
| The required checks pass on the pull request | GitHub refuses the merge without them |

## What happens to the rest

| The alert | Who gets it |
| --- | --- |
| The fix needs another major version, or fails the tests | The [agents](factory_agent.md) |
| It is for a file that the script does not update, such as a `package-lock.json`, or for a package that no tested app uses | The agents. The owner merges what the tests do not cover |
| That file steers agents or CI, such as one in `.claude` or `.github` | The owner, with an [issue](needs_help.md), because no bot may change it |
| The package is malware, whether or not a safe release exists | The owner, with an issue at the next check. It may have read keys already, and only the owner can replace them |
| No fixed release exists, or the package is on hold | Nobody, until that changes. The run's page lists it |

## When it runs

GitHub Actions has [no trigger for a new alert](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows),
so the workflow looks every 4 hours. GitHub can start a scheduled run hours late, and more starts a day make that matter less.

A release still has to be 3 days old, also for a critical alert. If one is being exploited, start a run with
`min_age_days=0`, as [below](#operating-it).

This replaces Dependabot's own pull requests, for security and for routine versions. So a package without an
alert stays on its version until somebody needs a newer one.

## How a run works

1. **Plan** ([dependencies.py](../src/triggers/dependencies.py)) reads the alerts and applies the rules above. The later jobs work on the same commit and
   check that the plan has not changed. When nothing is routine, it gives the agent one of the
   other updates, the most severe first, unless its last one is still open. The task
   lists the facts of each alert, because the agent cannot open them.
2. **Resolve** ([update_dependencies.py](../src/dark_factory/update_dependencies.py)) raises the version floors in `pnpm-workspace.yaml` or `pyproject.toml` and
   regenerates the lockfiles, one package at a time. A package that breaks a rule is rolled back,
   and the others continue.
3. **Land** (the same program) writes the floors again itself, repeats the checks against the registries and opens the
   pull request. When the tests pass, it approves and merges it. If a group fails, it closes the
   pull request and starts a new run that tries each package alone. A package that fails alone goes
   to the agent. If `main` got a new lockfile in the meantime, it stops and leaves the work to the next run. After the merge it
   waits for the workflows that run on `main`, and for production to report each service in
   `deploys`. Either can still fail, although the tests passed. The owner then
   [hears about it](needs_help.md). GitHub alone would tell only the bot that merged.

The resolve job reads whatever the registries send, so it cannot write to the repository or to the
cache that the tests read, and the land job treats its lockfiles as hostile. The land job never runs
a package manager.

The checks leave three gaps:

- **npm peers.** pnpm adds and drops optional peers itself, so the checks do not say whether one
  should be there. For a peer that a package did not have before, they do not check the version. In
  an agent's change, the same goes for any extra package that is already locked.
- **npm packages marked optional.** pnpm skips one that does not support the Node version, and the
  checks do not compare the marks.
- **Python dependencies.** `uv.lock` also says which package needs which, and the checks do not
  compare that with PyPI. So the tests should install what production gets and run `uv pip check`,
  which finds a package that is missing or has a wrong version, unless only an extra asks for it.

Someone who controlled the resolve job could use these to pick another version that is already
locked, or to leave a package out, but not to bring in other code. The tests run on the result.

These pull requests get no preview, because nobody opens one.

## Two bots

The land job acts as two GitHub Apps. The worker opens the pull request, and the reviewer approves
and merges it, because GitHub does not let anybody approve their own pull request. Here, that
approval means that the script's checks and the tests passed. The factory agent uses the same two
bots, and there an AI agent does the review. [The setup guide](setup.md#3-create-the-bots) says what
they may do.

## Operating it

- **Stop it:** `gh workflow disable factory-dependencies.yml`. To stop an update that is already
  running, cancel the run before its pull request merges.
- **Undo an update:** revert the commit, then add a hold so it does not return.
- **Hold a package:** add it to `holds` in [the settings](setup.md#settings) with a date, after
  which it is tried again. Until then, no update may change its version, including the update of
  another package.
- **Run it now:** `gh workflow run factory-dependencies.yml`. Add `-f packages="npm:vite"` for one
  package, or `-f min_age_days=0` for a fix that cannot wait 3 days.
- **When an update cannot land**, or a bot cannot sign in, it opens the issue "Factory needs help: Update
  dependencies", assigned to the owner. [It says what to do](needs_help.md), and closes itself after the
  next run that lands all updates.

To try it on your computer, or to include the packages that no tested app uses in a change that you
check yourself, run these commands in the folder of the repository, with a clone of this one beside
it. They read the alerts with `gh` and change the version files, and nothing on GitHub. Take the
Python version of the repository, because the check for wheels asks which one is running.

```bash
export GITHUB_REPOSITORY=<owner>/<repository>
python ../software-factory/src/triggers/dependencies.py --work ../work --include-untested
python ../software-factory/src/dark_factory/update_dependencies.py resolve --work ../work
```
