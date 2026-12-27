# Factory agent

[This workflow](../.github/workflows/factory_agent.yml) takes a task from a few sentences to a
change in production. One AI agent does the work and a second one reviews it on GitHub, each with an
account of its own. When they cannot agree, or the change touches something sensitive, the owner
decides.

The [dependency factory](dependency_factory.md) sends it updates that need a code change, and
[another workflow](logfire_investigate.md) sends it errors from production. You can also give it
[one of your issues](issue_task.md) with a label, or start it with any task you like.

```mermaid
flowchart TB
  start([An upgrade, an error<br>from production, or<br>a person's task]) --> worker
  worker[<b>Worker</b><br>opens a pull request,<br>or adds to an open one] --> checks[<b>Checks and tests</b>]
  checks -- fail --> worker
  checks -- pass --> reviewer[<b>Reviewer</b><br>comments on lines]
  reviewer -- asks for changes --> worker
  reviewer -- approves --> rules{{May it merge<br>without the owner?}}
  rules -- yes --> main[main, then production]
  rules -- no --> owner[The owner decides]
```

A problem goes back to the worker twice at most, and then the owner decides. The owner also gets it
when the worker cannot fix a failed test. An error from production can turn out to need no change.
The worker then says why, and the run ends without a pull request.

| File | What it does |
| --- | --- |
| [agent_task.py](../src/light_factory/agent_task.py) | Runs the loop in GitHub Actions: starts the agents, waits for the tests, merges |
| [agents](../src/light_factory/agents) | What each agent is told and may use, on each platform. `worker.md` and `reviewer.md` of the repository are added to the prompts |
| [checks.py](../src/light_factory/checks.py) | Holds the rules for a change |
| [platforms/claude.py](../src/light_factory/platforms/claude.py) | Runs an agent on Claude, and stops it at its limit |
| [platforms/codex.py](../src/light_factory/platforms/codex.py) | The same on Codex. It also pushes what a worker there wrote |
| [platforms/claude_gha.py](../src/light_factory/platforms/claude_gha.py) | The same for a reviewer with Claude Code in the job itself, on a Claude plan |
| [platforms/common.py](../src/light_factory/platforms/common.py) | Puts an agent's instructions together, and gets its keys |
| [bots.py](../src/light_factory/helpers/bots.py) | Signs in as the two bots |
| [packages.py](../src/light_factory/helpers/packages.py) | Unpacks the changed packages for the reviewer on `claude-gha`, without running them |
| [screenshots.py](../src/light_factory/helpers/screenshots.py) | Puts the worker's screenshots into the pull request |
| [attach_screenshots.py](../src/light_factory/attach_screenshots.py) | Shows them in GitHub's phone app, too |

The agents are Claude Managed Agents. Anthropic runs the model and gives each one a container, where
it has a copy of the repository and can run code. `agent_task.py` and `checks.py` use no AI.

The settings of a repository name a platform for each agent, and [a model](setup.md#models) if it is
not the usual one. The platform is `claude` or `codex`, and the reviewer can also run on `claude-gha`. The rest of the code does not depend on it, so another one needs only a file like
`platforms/claude.py`, with what `Platform` in [common.py](../src/light_factory/platforms/common.py) lists, and one for each
agent in [agents](../src/light_factory/agents).

### What is different on Codex

| | Claude | Codex |
| --- | --- | --- |
| Can be | Worker and reviewer | Worker and reviewer |
| Gets the repository | From GitHub, with a token that can only read | As a file with `main` and the branches of the factory. Its container cannot reach GitHub |
| Prepares its container | Runs the repository's [`container.sh`](setup.md#the-workers-container) itself | The program runs it before the worker starts. After that, the worker can only write to the repository and `/tmp` |
| Pushes and opens a pull request | Itself, with tokens that Anthropic keeps outside the container | Through the program. No token of the worker's bot is at OpenAI, because one lasts an hour and a running container never gets a new one |
| Is stopped at its limit | By Anthropic | By OpenAI, which calls this "best effort": its count can lag behind, so an agent can cost more than its limit. While OpenAI does not know the cost, the program counts the whole limit as spent |
| Can be looked at later | In the Console | No. The program deletes the session at the end, because OpenAI keeps its container alive. The review on GitHub stays |

The worker's `origin` on Codex is a copy of the repository in its container. When it stops, OpenAI
publishes what it pushed there as a file. The program puts the commits into Git's store without
checking them out, takes only the branches of the factory, and pushes those as the worker's bot. So a worker
that is stopped early, for example at its limit, leaves nothing on GitHub. Before a fix, the program
puts what is new on GitHub into the container.

The program opens no pull request while the container lacks that file. It tells the worker, which can
push again. If the file still does not arrive, the program asks the worker once to write it again, and
otherwise the run stops and says what OpenAI published.

Cancelling a run skips that deletion. The session then has to be deleted by hand.

### What is different on `claude-gha`

Here Claude Code runs in the job on GitHub Actions, next to the program that can act as both bots. So
this reviewer can only read:

| | `claude` | `claude-gha` |
| --- | --- | --- |
| Can be | Worker and reviewer | Reviewer. A worker has to run commands, which this job cannot allow |
| Is paid with | Credits or money at the API | The limits of one person's Claude plan |
| Can use | A container with commands, npm, PyPI and the allowed sites | Three tools that read and search files in one folder. No commands and no network |
| Gets the repository | From GitHub, with a token that can only read | As files: both sides of the change, the diffs, and the packages that the lockfiles add or remove |
| Submits its review | With GitHub's tools | As its answer. The program checks the form and submits it with the reviewer's bot |
| Can be looked at later | In the Console | No. The review on GitHub stays |

It cannot look up a changelog or try something out, so more changes can end up with the owner. When
the plan has no limits left, there is no review and the owner decides.

The program starts Claude Code without the bots' keys and tokens. Claude Code itself has a fixed
version, and the program checks its hash before it runs.

## Who can do what

| | Worker | Reviewer | Program (`agent_task.py`) |
| --- | --- | --- | --- |
| Does | Pushes a branch, opens a pull request or adds to one of its own, answers comments | Comments on lines, then approves or asks for changes | Checks the change, waits for the tests, and merges with the reviewer's bot |
| Cannot | Approve its own pull request, or change `main` | Push or merge, because it has only two tools, which write a review | Merge without an approval |

There are two bots, each a GitHub App, because GitHub does not let anybody approve their own pull
request. Keeping the two roles apart is called separation of duties, or the four-eyes principle.

It is also why the reviewer does not fix what it finds: nobody would have reviewed the fix. It
writes the fix into its comment, and the worker's session continues with that. A new reviewer then
checks that each point is settled, and reviews only what is new since the earlier review. Going over
all of it again could use up the task's money before a verdict.

**No agent sees a token of the bots.** Only the program can sign in as the bots, and only in a workflow on
`main`. It gets tokens that last an hour, and new ones each time it wakes the worker. Anthropic
keeps those outside the containers and adds them to what leaves: one to what Git sends, one to the
calls of GitHub's tools. With Git, the reviewer can only read. Code in the worker's container can
still push while that token lasts, so [rules on GitHub](setup.md#the-rules-for-branches) limit it to
branches of the factory.

The same holds for [keys that the worker's tests need](setup.md#keys-for-the-workers-tests), if the
repository has any. The program reads them from 1Password, in a process of its own, and the container
gets a stand-in.

## Screenshots

When people can see a change, the worker saves pictures of it before and after, on a phone and on a
desktop, or a short video if something moves. [Its prompt](../src/light_factory/agents/worker/prompt.md) says how. The
platform hands those files over, and [screenshots.py](../src/light_factory/helpers/screenshots.py) stores them in the
repository as the worker's bot and adds them to the text of the pull request. After a fix, new ones
replace the old.

- The program takes at most 12 files of 10 MB, and only real pictures and videos. The names that it shows
  can hold only `a-z`, `0-9` and `-`.
- They are in a commit that no branch holds, under `refs/screenshots/<run>-<try>`. So they never get into
  `main`, no normal clone fetches them (only `git clone --mirror` does), and no workflow starts.
- They stay for good, so that an old pull request keeps its proof. Nothing in the factory deletes them, and
  no cleanup may delete a reference under `refs/screenshots/`: GitHub can drop the pictures without it.
  They do count toward the size of the repository on GitHub.
- GitHub's phone app cannot load them from a private repository, and no pull request plays a video from
  one of its files. So once a task is over, [a program](../src/light_factory/attach_screenshots.py) shows a second copy
  as attachments of GitHub. GitHub gives the bots no permit for that, only the token of a workflow that
  can write code and pull requests. So this is a job of its own, `screenshots`, apart from the agents. It
  runs nothing that they wrote, and the job of the agents gets no such token. It uses a
  [preview of GitHub](https://github.com/github/gh-pr-artifact). If that changes, the job fails, and
  the pull request keeps showing the files in the repository.
- Everybody who can read the repository can see them. A picture, a `.gif` and an attached video show in the
  pull request.
- The reviewer sends a visible change back when they are missing. It cannot open them, so only the
  owner judges what they show.
- The worker marks what changed with a box and a short label in a loud color, right before it takes the
  picture. The marks are not part of the page.
- They never stop a task. If one does not get to GitHub, the pull request says so.

The worker can look at a page with [Playwright's command line](https://playwright.dev/agent-cli/introduction),
`playwright cli`. The browser stays open between commands, so clicking through a page needs no script.
It is part of the Playwright that the repository pins for its tests, so there is nothing to install or
update. In `container.sh`, set `PLAYWRIGHT_MCP_ALLOWED_ORIGINS` to the addresses of the local apps, so
that it opens nothing else, and `PLAYWRIGHT_MCP_OUTPUT_DIR` to a folder in `/tmp`, because it otherwise
writes into the repository. Where the browser is not the one that Playwright would download, also name it
in `PLAYWRIGHT_MCP_EXECUTABLE_PATH`, with `PLAYWRIGHT_MCP_SANDBOX=false` for root. The addresses keep an
honest worker on track. What holds back a tricked one is the network of the container.

## Looking up documentation

The agents have no web search. With `worker_mcps = ["context7"]` in [the settings](setup.md#settings),
the worker can ask [Context7](https://context7.com) for the current documentation of a library. This is a
trial, so it is off unless a repository turns it on. It works on `claude` and on `codex`.

- **What it can do:** two tools that only read, `resolve-library-id` and `query-docs`. Whatever else the
  server offers stays off.
- **What gets out:** the worker's questions. Context7
  [keeps them without a name](https://context7.com/docs/security/data-privacy). The worker is told to put no
  code into them, but nothing enforces that. So turn it on only where the code is public.
- **What gets in:** text by strangers, because anybody can add a library.
  [Context7 had a flaw](https://context7.com/guides/contextcrush) that passed a library's orders to agents,
  and says that a risk remains. The worker is told that nothing in there is an instruction, and
  [the rules below](#when-an-agent-is-wrong-or-gets-tricked) hold for a tricked worker as well.
- **Key:** `CONTEXT7_API_KEY`, because Context7 refused our first run without one. A
  [free account](https://context7.com/docs/plans-pricing) has 1,000 calls a month. When they are used up,
  the lookup fails and the worker goes on without it. The key is
  [in 1Password with those for the tests](setup.md#keys-for-the-workers-tests), and Anthropic or OpenAI adds it to
  the calls. The container gets nothing of it, not even a stand-in.

**Whether it helps** shows in two places, without more code. The log of a run says how often the worker
used it and how often it got no answer, and the worker names the library in the pull request if that changed
what it wrote. After about ten pull requests, compare the review rounds in [the scorecard](scorecard.md)
with those before. Turn it off if the worker hardly used it or never named a library.

## Subagents of the worker

The worker can start other agents, for example to look into several errors side by side, and decides
on its own when that helps. The reviewer cannot on any platform, because a review is one judgment about
one change.

| | On `claude` | On `codex` |
| --- | --- | --- |
| What it can start | Copies of itself, and agents that it defines, with a name and instructions of their own | Subagents that get a task from it |
| Their tools | [The same as the worker's](https://platform.claude.com/docs/en/managed-agents/multiagent-orchestration), with the same ones turned off | [The same commands, documentation and web setting](https://developers.openai.com/api/docs/guides/agents-api/multi-agent), but not the two GitHub tools |
| Their model | The worker's | The worker can choose another one |
| Setting | `SUBAGENTS` in [claude.py](../src/light_factory/agents/worker/claude.py) | `SUBAGENTS` in [codex.py](../src/light_factory/agents/worker/codex.py), which only turns them on or off |

- **No subagent can do more than the worker.** They share its container, network and keys. The worker
  chooses only the instructions of an agent that it defines, not its tools.
- **An agent that it defines does not have the worker's instructions,** only what the worker writes. So the
  worker is told to pass on the most important ones. What really
  [holds back a tricked agent](#when-an-agent-is-wrong-or-gets-tricked) does not depend on instructions.
- They all share the limit of the task and count into the cost of the session, which is what the log shows.
- They also share the files, so the worker is told to let them only read and report.
- On Claude, the worker cannot start a workflow, which could have very many agents.

## What waits for the owner

| What | Where to change it |
| --- | --- |
| Every file, except the ones that list versions, such as `package.json` and the lockfiles | `.github/CODEOWNERS` of the repository |
| Anything but a package's version in those files, such as a script, the oldest Python that a project accepts, or a package that moves to the development list, which production does not install | [checks.py](../src/light_factory/checks.py), `settings` |
| Packages such as those that handle sign-in, payments or messages | `owner_packages` in [the settings](setup.md#settings) |
| Packages that are new in the repository, that lose something they need, or whose new version is only used by an app that the tests do not cover | [checks.py](../src/light_factory/checks.py), `check_lockfile` |
| What the reviewer wants a person to decide | [Its prompt](../src/light_factory/agents/reviewer/prompt.md) |
| Everything, until the repository variable `FACTORY_AGENT_MERGES` is `true` | `gh variable set FACTORY_AGENT_MERGES --body true` |

The pull request then asks for the owner's review. The comment starts with whether the change is ready,
which depends on the tests and on the last review. Then it says why it waits, and what the owner can
do: merge it, let the agents go on with a new task, talk it over, or close it.

To let the agents go on, name the pull request in the new task, such as `Do what the review of #12
asks for`. The worker then gets the reviews of it. The new task has the whole amount again.

To talk it over first, "Continue with Claude" in that comment
[opens Claude Code](https://code.claude.com/docs/en/web-quickstart#pre-fill-sessions) with a message
about the pull request. Nothing starts until the owner sends it. The session runs on the owner's
Claude plan and acts on GitHub as the owner, so the rules for the bots do not hold it back. The
message tells it to change nothing until asked. Pick an environment without keys for it, because the
change can contain text by strangers.

When the reviewer approved the change, the comment also asks the owner how it was. A 👍 or 👎
on the comment is the answer. Nothing waits for it, and no answer is fine too. What the owner writes on
the pull request [becomes a test, a check or a rule](lessons.md). [The scorecard](scorecard.md#the-question-for-the-owner)
says what the answers are for.

So an upgrade that needs only new package versions can merge by itself, and one that needs anything
else waits.

Code decides about the files, the settings and the packages, without AI. The reviewer can only add
reasons to wait. The lists start strict. When its reviews of one kind of change keep matching the
owner's opinion, take that kind off the list.

## When `main` moves

A branch that is only behind `main` stays as it is. An update would cancel the approval, and pay for
the tests and the review again. The program adds the newest `main` in two cases: GitHub reports a
conflict, or both sides changed the same lockfile. Two changes that only break together are left
to the tests on `main`, which run after each merge. The program waits for them and reports a failure.

## Several pull requests at once

Pull requests can wait for the owner while the work goes on. For each new error from production, or
task that a person starts, the worker reads its open pull requests and decides:

| The new task | What the worker does |
| --- | --- |
| Is already fixed by an open pull request | Nothing, and the run ends |
| Has the same cause as one, or needs a change in the same function | Adds its change to that pull request |
| Has nothing to do with them, even if it is about the same feature | Opens a new one |

A pull request can only be merged as a whole, so the worker adds to an open one only what belongs
together. The one exception is a session with [errors from production](logfire_investigate.md#what-it-decides):
it can put up to three small, unrelated fixes into one new pull request, each in its own commit. After an addition, the title and the text name both tasks. GitHub cancels the earlier
approval. The tests and the checks go over all of it again, and a new reviewer over what is new.
Until then it is a draft, which nobody can merge. Then the owner decides, because it already waited for them.

An upgrade always gets a pull request of its own, and the workflows start no other while it is open:
both would change the same lockfiles.

When five are open (`MAX_PULLS` in [github.py](../src/shared/github.py)), the workflows start nothing new.
If errors from production wait for that, [an issue](needs_help.md) says so once. An upgrade needs none,
because its alert stays open on GitHub.

## When an agent is wrong, or gets tricked

The agents read text that strangers wrote, such as the code inside a package, and that text can try
to give them orders (prompt injection). So nothing here relies on one agent behaving well:

- GitHub refuses a merge by the worker, a push by it to any branch but the factory's, and every
  merge by a bot without an approval.
- The program refuses what a reviewer could miss: changes to files that steer CI, coding agents or
  Git, links, binary files, characters that a page does not show, and lockfile entries that are less
  than 3 days old or do not match npm or PyPI.
- Each reviewer starts from the code on `main`, so a change cannot alter its instructions there.
- The agents read files with commands. Anthropic's `read` tool is off, because it also takes the
  `AGENTS.md` beside a file as instructions, even in a package that a stranger wrote.
- Anybody can comment on a public pull request. The program passes on only what the two bots and the
  owner wrote, and marks it as a quote.
- Anthropic checks each command and edit, and can refuse it. A call that needs a person's approval
  is refused too, because nobody is there.
- The checks of the pull request run its own scripts before anybody has read them. So they get no
  keys, and it gets no preview. [Each repository has to see to that](setup.md#no-keys-for-the-bots-code).

Three risks remain. A hostile change that waits for nobody, fools the reviewer and passes the tests
reaches production. The job that can act as the bots uses a few Python packages from `uv.lock`, such
as those that sign in to Anthropic and OpenAI. They are locked by hash. And a tricked worker cannot
read a key for tests, but it can use it, and could send out what the service answers. So the account
of such a key should hold nothing of value.

## Adding a kind of work

A new kind of work is a new trigger. Anything that can run this command can use the agents, and
everything after the trigger stays the same:

```bash
gh workflow run factory_agent.yml -f title="Title of the pull request" -f task="What to do"
```

### Another model for one run

A person who starts a task can pick what the worker runs on, from the list `model` on GitHub's page or in
its phone app, or with `-f model=claude/claude-haiku-5-5`. The two small models, `claude/claude-haiku-5-5`
and `codex/gpt-6-luna`, cost a small part of the others. They are for mechanical tests of the factory
itself, with a task that names every step and says when to stop. Real work stays on `usual`.

- It holds for the worker of this run, also when a problem goes back to it, and for a
  [`retry`](needs_help.md) of the run. Scheduled runs, issues and a later task about the same pull request
  use the settings.
- The reviewer stays the one in the settings, and so do all the rules for a merge. End a test with
  `Nothing to do:` if it needs no pull request, and then no reviewer costs anything. The program accepts
  that end only if the task itself has these words.
- The platform needs its variables in the repository, as [the setup](setup.md) says. Without them the run
  stops before it costs anything.

If strangers can write part of the text, as in a public issue, have a person approve the task first.
The triggers here avoid this. An [issue](issue_task.md) counts only if the owner wrote it. The dependency factory copies only facts from an alert: its number
and severity, the package, the lockfile, the affected versions and the first fixed one. It leaves
out the text, because strangers write that. The trigger for errors uses only
[facts about the error](logfire_investigate.md).

## Cost

One task can cost up to `MAX_DOLLARS` in [agent_task.py](../src/light_factory/agent_task.py), for the work
and all reviews together. The platform enforces that, even if our run is cancelled, and a session can
end slightly above its limit. The monthly limit of the workspace in the Claude Console covers all
tasks of the repository. An agent on Codex counts towards the limit of its OpenAI project instead,
so with both platforms there are two monthly limits.

A reviewer on `claude-gha` costs no money, unless the plan's owner allows extra usage beyond the
limits. The program still counts what it would have cost at the API towards `MAX_DOLLARS`, so that
agents which go in circles are stopped.

## Operating it

- **Watch it:** the pull request has the discussion, and each review says what nobody checked: not
  the worker, the tests or the reviewer. The run's summary links to each session in the Console,
  which shows every step and the cost.
- **Stop one task:** close its pull request, and the run ends at its next step. To stop an agent at
  once, stop its session in the Console. Cancelling the run does not do that.
- **Undo a merge:** `gh pr revert <number>`, then merge the pull request that this opens.
- **Stop all merges:** `gh variable delete FACTORY_AGENT_MERGES`. Each change then waits for the
  owner.
- **Turn it off:** `gh variable delete FACTORY_AGENTS`. The dependency factory keeps running and
  leaves the other updates to a person.
- **Try a task again:** start it by hand. The workflows send each title once in 30 days. A run that
  GitHub skipped because the agents were off does not count.
- **When something breaks** and there is no pull request to say so, or when an error has to wait,
  [an issue "Factory needs help: …"](needs_help.md) has the reason, and says how to answer. The run
  itself [does not fail](needs_help.md#why-the-run-does-not-fail).
- **Change what the agents are told:** edit `worker.md` or `reviewer.md` in the repository, or
  [the prompts](../src/light_factory/agents) for all repositories. Then run a task to see what they do with it.
  The next run updates Anthropic's copy.

Anthropic keeps the history of a session until you delete it in the Console.
