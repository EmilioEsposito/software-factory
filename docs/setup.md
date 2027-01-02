# Setting it up

Nothing merges, runs an agent or costs money until the last step.

## 1. What the repository needs

- **Tests on every pull request**, in a workflow named `tests.yml`, with its jobs as required checks
  on `main`. They are the only review that a routine update gets, so they have to install and build
  what production does. The workflow also has to run on `main` itself, where the factory looks after
  a merge whether everything still passes. Leave "Require branches to be up to date before merging"
  off, because it reruns all of them for every open pull request after each merge.
- **Lockfiles**: a `pnpm-lock.yaml` with its `pnpm-workspace.yaml` at the root, and a `uv.lock` for
  each Python project.
- **Pinned versions**: `.python-version`, `.nvmrc` and `packageManager` in `package.json`.
- **Dependabot alerts**, but not Dependabot's own pull requests: turn its security updates off in the
  settings, and have no `dependabot.yml`. Nothing here lands those.
- **Malware alerts**, in the same settings. They are free, and [one goes to you](dependency_factory.md#what-happens-to-the-rest).
- **CodeQL**, if you like, with its default setup. It is free for a public repository. The agents wait for it
  and [fix what it finds](factory_agent.md) in their pull requests. Without it, nothing changes.
- **Errors in Logfire**, for the third workflow. Production has to send the commit that it runs as
  `service_version`, and its code has to be in the folder `/app`.

## 2. Copy the files

Copy [example/.github](../example/.github) and change each file:

- **The workflows**: put the version of uv that your repository uses after `uv_version`.
  They run the newest code of this repository. Put a commit after each `@` instead of `main` if you
  would rather choose when to update. Keep the names of the files, because the
  factory looks up its earlier runs by them, and the policies below name two of them. The `name` at the
  top of a file is only what GitHub shows.
- **`settings.toml`**: see [below](#settings).
- **`worker.md` and `reviewer.md`**: these become a part of [the prompts](../src/light_factory/agents). The
  worker needs the commands that prepare its container and run the tests. The reviewer needs to know
  what the tests covered.
- **`container.sh`**: it prepares [the worker's container](#the-workers-container), so that the worker can run
  your apps and tests there. It is optional.
- **`prepare.sh`**: it runs in the jobs `resolve`, `task` and `investigate`, for example to change
  which certificates a job trusts. It never runs in the job that merges routine updates.
- **`CODEOWNERS`**: every file needs you, except the ones that only list versions.

Then create [the label for issues](issue_task.md#setting-it-up).

### Settings

The file needs every name in this table. A missing or an unknown one stops the run.
When that stops an agent, [an issue "Factory needs help: …"](needs_help.md) names the mistake.

| Name | What it says |
| --- | --- |
| `owner` | The person on GitHub who decides about everything that waits |
| `deploys` | The statuses that a commit on `main` gets when production runs it. Railway, for example, sets one for each service. With an empty list, the factory does not wait for a deploy |
| `updates.python` | Each folder with a `pyproject.toml` and a `uv.lock` |
| `updates.tested_apps` | The pnpm apps that the tests build and test. An npm package is only routine if one of them uses it |
| `holds` | Packages that stay on their version until a date, with the reason: `vite = { until = 2027-02-01, reason = "breaks the build" }` |
| `agents.worker`, `agents.reviewer` | The platform that each agent runs on: `claude`, [`codex`](#an-agent-on-codex), or for the reviewer also [`claude-gha`](#a-reviewer-on-your-claude-plan). Add a [model](#models) to choose another than the usual one |
| `agents.allowed_hosts` | What the agents can reach besides npm, PyPI and the repository itself. Leave out any site that takes uploads, because a tricked agent could send something there |
| `agents.owner_packages` | Patterns for the packages that wait for you, such as those for sign-in, payments or messages |
| `agents.worker_keys` | The keys that the worker's tests may use, each with the hosts that may get it: `{ CLERK_SECRET_KEY = ["api.clerk.com"] }`. With `{}` it has none. See [below](#keys-for-the-workers-tests) |
| `agents.worker_mcps` | The MCP servers that the worker may ask, besides GitHub's. With `[]` it has none. The only choice is `context7`, which needs `CONTEXT7_API_KEY` in 1Password first: [what that means](factory_agent.md#looking-up-documentation) |
| `errors.project` | The project in Logfire, with its organization |
| `errors.services` | The services whose errors count |
| `errors.folders` | The folders with your own code |

### The worker's container

The worker should be able to start your apps and look at them. For that, `container.sh` installs the
tools and packages that the repository pins, and starts what the apps need, such as a test database.
When it runs depends on the platform:

| Platform | When it runs |
| --- | --- |
| `codex` | The factory runs it before the worker starts, because the worker itself can only write to the repository and `/tmp` there. Its output is in `/tmp/container.log`. If it fails, the worker still starts |
| `claude` | The worker runs it first, because Anthropic offers no step before that. It can change the system there |

So `worker.md` tells the worker to run it if it has not run yet, as
[the example](../example/.github/software-factory/worker.md) does. These rules make it work in both
places, and in any other container, such as that of a cloud session of your own:

- It can run again without harm.
- At the end, it writes the settings that each shell needs into a file in `/tmp`, such as `PATH` and
  the address of the test database. No file means that it did not work.
- It keeps caches in `/tmp`, so that the worker can still install a package on Codex.
- It downloads only from npm, PyPI and `agents.allowed_hosts`. OpenAI's container is a Debian without
  Postgres or a browser. Its list of package sources names `snapshot.debian.org`, so to install those,
  allow that host, or allow `deb.debian.org` and give `apt-get` a list that names it.
- It holds no key. Local values, such as the password of the test database, are made up.

## 3. Create the bots

The factory acts as two GitHub Apps. The worker opens a pull request, and the reviewer approves and
merges it. It takes two because `main` needs an approval, and GitHub does not let anybody approve
their own pull request. The workflow's own token cannot replace them: GitHub does not count the
tests that it starts towards the required checks.

1. Create two private GitHub Apps on the account that owns the repository, one for each role, with
   no webhook and two repository permissions: Contents and Pull requests, both read and write. The
   reviewer never pushes, but it merges, and GitHub counts an approval only from an App that could
   push. Give them nothing else: with Administration, an App could change the rules below.
2. Install both Apps on this one repository.
3. Create a GitHub environment named `factory` that only the branch `main` can use.
4. Let the workflows sign in as the Apps, in one of two ways.

| Who owns the repository | How the Apps sign in |
| --- | --- |
| An organization | A policy on each App says which workflows can act as it. There is no key |
| A person | Each App has a private key, because GitHub offers the policies only for private Apps that an organization owns |

**With policies**, GitHub trusts the workflow itself, as Anthropic does in [the next
step](#4-give-the-agents-an-account). GitHub calls this [workload
federation](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/workload-federation-in-github-apps),
and it is a public preview since December 2026. On the page of each App, under Credentials and then
Workload federation, add two policies for this repository:

| | For the updates | For the agents |
| --- | --- | --- |
| Workflow file | `.github/workflows/factory-dependencies.yml` | `.github/workflows/factory-agent-task.yml` |
| Branch | `main` | `main` |
| Trigger events | `schedule` and `workflow_dispatch` | `workflow_dispatch` |
| Additional claim | `environment_node_id` is the ID of the environment | The same |

The form does not accept the name of the environment. This prints its ID, which changes if you ever
create the environment again:

```bash
gh api repos/{owner}/{repo}/environments/factory --jq .node_id
```

Then remove the keys of the Apps from `secrets` in both files in your repository.

**With keys**, generate one on the page of each App, save it in the environment `factory`, and
delete the file. As a repository secret, a workflow on any branch could read it.

```bash
gh secret set FACTORY_APP_PRIVATE_KEY --env factory < the-worker-key.pem
gh secret set REVIEWER_APP_PRIVATE_KEY --env factory < the-reviewer-key.pem
```

### The rules for branches

GitHub enforces these (Settings, Rules, Rulesets). Exempt the repository's administrators, so that
you can still merge and push without anybody's approval.

| Branches | Rule | Reason |
| --- | --- | --- |
| `main` | Changes need a pull request with an approval, by an account that did not push the last commit. Files that `CODEOWNERS` gives to you need your approval. A new commit cancels earlier approvals | No bot can change `main` alone |
| All, except those that start with `factory-agent/` or `dependency-factory/` | Nobody can create, change or delete them. The reviewer bot may change `main`, but only by merging a pull request | The worker cannot merge a change that waits for you, or add a commit to a person's pull request |

If another bot makes branches in this repository, such as Dependabot, leave those out of the second
rule as well.

### No keys for the bots' code

The checks of a pull request run its own scripts, before anybody has read them. So look at each
workflow that a pull request starts, also when it is closed, and at each preview that a host makes.
If one of them gives a key to those scripts, leave out the branches of the bots, or let the job
check out `main`. The bots cannot change the workflows themselves, because their Apps lack the
permission.

It is not enough that a job skips drafts. The factory also marks a pull request as ready when the
reviewer did not approve it, because then you have to decide. If a test needs a key, let it wait
until you have read the change and run all jobs again yourself:

```yaml
if: ${{ !startsWith(github.head_ref, 'factory-agent/') || github.triggering_actor == '<you>' }}
```

## 4. Give the agents an account

There is no API key. GitHub signs a statement of which workflow is running, and Anthropic exchanges
it for a token that lasts 10 minutes. This is workload identity federation, also called keyless or
OIDC sign-in.

1. In the Claude Console, create a workspace for this repository with a monthly limit.
2. Under Workload identity, add GitHub Actions as an issuer, a service account that belongs only to
   that workspace, and a rule with the scope `workspace:developer`. The rule should accept only the
   subject `repo:<owner>/<repository>:environment:factory`, the owner's ID, the branch `main` and
   the event `workflow_dispatch`. If the repository was created, renamed or transferred after
   July 15, 2026, its subject
   [also contains IDs](https://docs.github.com/en/actions/reference/security/oidc#immutable-subject-claims).
   This command shows how it starts, in `sub_claim_prefix`:

   ```bash
   gh api repos/<owner>/<repository>/actions/oidc/customization/sub
   ```

3. Save the four IDs as repository variables. They are not secrets: `ANTHROPIC_ORGANIZATION_ID`,
   `ANTHROPIC_SERVICE_ACCOUNT_ID`, `ANTHROPIC_WORKSPACE_ID` and `ANTHROPIC_FEDERATION_RULE_ID`.

### Models

Each agent has the first model of its platform, unless the settings name another one after a slash,
such as `reviewer = "claude/claude-sonnet-5-6"`.

| Platform | Models |
| --- | --- |
| `claude` | `claude-opus-5-6`, `claude-sonnet-5-6`, `claude-haiku-5-5` |
| `claude-gha` | `claude-opus-5-6`, `claude-sonnet-5-6` |
| `codex` | `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6-luna` |

A cheaper reviewer can miss more. It is the only one who reads a change that merges without you.

The last model of `claude` and of `codex` is a small one, for mechanical tests of the factory. Leave the
settings as they are for those, and [pick it for one run](factory_agent.md#another-model-for-one-run).

### Keys for the worker's tests

Leave `worker_keys` empty if the tests can do without a real service. A key helps when they cannot,
for example to sign in to a page. The worker's container never gets the key itself, only a stand-in.
The platform puts the real one into a header on the way to the hosts that you name. The reviewer gets
neither.

A tricked worker cannot read the key, but it can use it: everything that the key allows, it can do,
and it sees the answers. So give it a key that opens nothing of value:

1. Create a separate account or test instance at the service, only for the factory. Nothing that
   people use may trust it, not even your development site.
2. In 1Password, create an Environment with the names in `worker_keys`, with `CONTEXT7_API_KEY` if `worker_mcps` has `context7`, and a service account that can
   read this one Environment and no vault. The program refuses an account that can read more. You can
   add a key there before `worker_keys` names it. Until then the worker does not get it, and a
   warning on the run says so.
3. Save the service account's token in the GitHub environment `factory`:

   ```bash
   gh secret set OP_SERVICE_ACCOUNT_TOKEN --env factory
   ```

4. Name that secret in `factory-agent-task.yml`, as [the example](../example/.github/workflows/factory-agent-task.yml)
   does, and the keys in `settings.toml`.
5. Say in `worker.md` which tests use them. A value that is not secret, such as a publishable key,
   can stand there too.

A stand-in works only for a client that sends the key as it is, in a header. It fails where code
checks the format of the key, signs with it, or sends it in the body of a request.

The program deletes the platform's copy when the task ends. If you cancel the run, delete its vault in
the Claude Console yourself.

### An agent on Codex

The worker, the reviewer or both can run on Codex instead, in OpenAI's
[Agents API](https://developers.openai.com/api/docs/guides/agents-api/overview), which is in beta.
OpenAI then gets a copy of the repository for each session, with the history of `main` going back
about 500 commits. OpenAI takes at most 50 MiB. This also needs no API key.
[What an agent can do on one platform and not on the other](../src/light_factory/agents/README.md#what-differs-between-the-platforms)
is worth a look before you switch.

1. On the OpenAI platform, create a project for this repository. Under its limits, set a monthly one
   and turn on "Enforce a hard limit". Without that, OpenAI only sends a message.
2. Add a workload identity provider with the issuer `https://token.actions.githubusercontent.com` and
   the audience `https://api.openai.com/v1`, as
   [OpenAI describes](https://developers.openai.com/api/docs/guides/workload-identity-federation/github-actions).
3. Map it to a service account of that project. The mapping should need these claims: the same `sub`
   as in the rule for Anthropic, `ref` with `refs/heads/main`, and `event_name` with
   `workflow_dispatch`. Make the account in the same form, because the other form for a
   service account also makes an API key. Restrict its permissions to these:

   | Permission | Value |
   | --- | --- |
   | Agents, Vaults, Files | Write |
   | List models | Read |
   | Model capabilities > Responses | Write |

4. Save the two IDs as the repository variables `OPENAI_IDENTITY_PROVIDER_ID` and
   `OPENAI_SERVICE_ACCOUNT_ID`. They are not secrets.
5. Write `reviewer = "codex"` or `worker = "codex"` in `settings.toml`. To go back, write `claude` again.

The worker also needs [its `container.sh`](#the-workers-container) to work in OpenAI's container, which
lacks tools that Anthropic's has. Look closely at its first task.

### A reviewer on your Claude plan

The reviewer can also run with Claude Code inside the job on GitHub Actions, as `claude-gha`. That is
paid with the limits of one person's Claude plan. It shares those limits with everything else that
person does with Claude, so a busy day can leave a pull request without a review. Then the owner
decides.

Unlike the other two, this needs a stored secret: a token for that person's plan. It lasts a year,
and whoever has it can use up the limits.

1. On your own computer, run `claude setup-token` and sign in. It prints the token once.
2. Save the token in the environment `factory`. This command asks for it, so it does not end up in
   the history of your shell:

   ```bash
   gh secret set CLAUDE_CODE_OAUTH_TOKEN --env factory
   ```

3. Keep the line with `CLAUDE_CODE_OAUTH_TOKEN` under `secrets` in your `factory-agent-task.yml`. GitHub
   passes on only the secrets that the file names.
4. Write `reviewer = "claude-gha"` in `settings.toml`. To go back, write `claude` again.

## 5. Let it read the errors

Create a read token in Logfire, and a second GitHub environment named `factory-logfire` that only
the branch `main` can use. Save the token there as `LOGFIRE_GHA_TOKEN`. It can read all text in
Logfire, so it stays away from the environment of the agents.

Production should not copy a caller's `baggage` header onto its records. Otherwise a stranger could
write some of [the facts](logfire_investigate.md#what-the-agent-gets-to-see) that the agent gets.

## 6. Turn it on

Each line is a repository variable. Watch the result of one before you set the next.

| Variable | What starts |
| --- | --- |
| `FACTORY_APP_CLIENT_ID` and `REVIEWER_APP_CLIENT_ID`, from the Apps' pages | The routine updates, which merge by themselves |
| `FACTORY_AGENTS`, set to `true` | The agents. Everything that they write waits for you |
| `FACTORY_AGENT_MERGES`, set to `true` | Changes by the agents merge by themselves, unless a rule gives them to you |

`gh variable delete` turns the same part off again.

## 7. Schedule the weekly skills

Two parts need a coding agent that reads and judges, so they are skills in this repository:

| Skill | What it does |
| --- | --- |
| [weekly-lessons](../.claude/skills/weekly-lessons/SKILL.md) | Turns what you said about the pull requests into tests, checks and rules, and opens a pull request |
| [weekly-report](../.claude/skills/weekly-report/SKILL.md) | Reports how the factory did since the last time, and the one thing to improve |

Any scheduler for coding agents can start them, such as a scheduled task of Claude Code or Codex. Give it
access to this repository and to yours, and keep its prompt this short, so that all the logic stays here:

```text
Follow the skill .claude/skills/weekly-report/SKILL.md on main of <owner>/software-factory,
for the repositories <owner>/<one> and <owner>/<two>. The folder for the reports is <a private folder>.
```

## A new version

Change the commit in all four workflows of the repository, in one pull request. Compare them with
[the example](../example/.github/workflows) at that commit first, because GitHub does not start a run
that lacks an input or a permission. If something breaks, revert it.
