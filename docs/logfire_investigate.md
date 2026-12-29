# Errors from production

Twice a day, [this workflow](../.github/workflows/factory-errors.yml) looks for errors in
Logfire and gives all that are not settled yet to one session of the
[factory agent](factory_agent.md). The agent decides which matter most, fixes those in a pull request,
and gives a reason for each of the others. A change to code waits for the owner.

It does not replace an alert. Logfire can still tell a person about an error within minutes.

## What the agent gets to see

It gets facts about an error, and never its text:

| Fact | Example |
| --- | --- |
| What went wrong | `sqlalchemy.exc.OperationalError`, status `400` from `api.example.com`, or an argument that a tool refused, without its value |
| Where | The line of code, and the route, the scheduled job, the AI tool or the event that the program logged. Also the service, if the settings name several |
| When and how often | The first and the last time, how often in the last week and the last day, and the longest that it took |
| What happened around it | If the same tool worked later in the same request or job, and if another version was starting within a minute |
| In which code | The commit that production ran the last time |

The text of an error can hold private data, such as a customer's message. It can also hold words
that a stranger wrote to steer an AI (prompt injection). The agent can push to the repository, which
may be public, so either could do harm. For that reason
[errors.py](../src/triggers/errors.py) asks Logfire only for the facts, and it
leaves out one that does not look as it should.

Some names can come from outside, so they count only if the code of the repository contains them:

| Name | How a stranger could choose it |
| --- | --- |
| A tool, an argument, an event or the ID of a job | An AI model can invent one, for example because a message told it to |
| The host that answered | A browser picks the one that takes its notifications |
| A line of the code | The text of an error can hold a line that looks like one |

Logfire can also copy a caller's `baggage` header onto the records, so production should not read
that header.

Some errors cannot be explained from facts alone. If such an error did harm, the agent does not
guess. It says what to look for in Logfire, and an [issue of its own](needs_help.md) passes that on
to the owner, who can answer there with what the text says. "Errors from production" has the link to the error.

## What it decides

The agent reads the code behind every error before it fixes one. Harm comes first, then what goes on or
grows. Age and count alone decide nothing. Every error gets one of these, with a reason:

| Decision | When | When a session gets the error again |
| --- | --- | --- |
| Fix in #12 | That pull request of the agent is meant to fix it | It happens again in production with that pull request merged and live |
| Fix in another change | The agent found that something else fixes it, such as a later commit or an open pull request | It happens again in production with that code live |
| To fix next | It needs a fix, but not in this pull request | The next run |
| Wait and see | It did little harm, and the facts are too thin | It happens again |
| Nobody has to act | The code deals with it, or it did no harm | It gets three times as frequent, and at least 5 a week |
| You have to look | It did harm or could, and only the text in Logfire can say why | Only after the owner answers in the issue "Factory needs help: …" |

**Settled means that the agents leave an error alone for now,** and not that a fix is merged or live. Every
decision settles an error, except "To fix next". An error that a session got and did not decide about,
"Not decided yet", is not settled either. The pull request itself shows if it is merged: the issue names it
as soon as it is open, and nothing updates the row after a merge.

**The issue "Errors from production"** in the repository lists the decisions of the last 30 days with
their reasons. There is one in each repository, and it stays open. The program reads it back in the
next run, so it is also the factory's memory. It asks the owner for nothing.

A row goes away 30 days after its last decision, when the program next writes the issue. If the error
still happens then, it counts as new, whatever the decision was. With more than 40 errors, the oldest
go sooner.

The issue is only a pointer, because everybody can read it if the repository is public. It has the short
name of an error, a reason of at most 100 characters, and two links that only the owner can open: the error in
Logfire, and the session of the agent. What an error did to people is only in the session. A run that
fails shows the link in place of the agent's words.

**Up to three small fixes can share a pull request,** also when they have nothing to do with each other. Each
one has a commit and a test of its own. A fix that is large, uncertain or sensitive goes alone. If one of
several gets stuck in the tests or the review, the agent takes it out and the others go on. To undo one
after a squash merge, take its commit from the pull request:

```bash
git fetch origin refs/pull/<number>/head
git show <commit> | git apply --reverse
```

**The agent can start subagents** to look into several errors at once, and decides itself if that
helps. [What a subagent can do](factory_agent.md#subagents-of-the-worker) has the limits.

### What stays in code

The agent chooses the order and the reasons. It does not choose these:

- A session costs at most what any [task](factory_agent.md) may.
- A run starts nothing while an agent is at work, or while five pull requests of the agent are open. In
  the second case, [an issue](needs_help.md) tells the owner that errors wait.
- An error that three sessions leave unfinished goes to the owner. A session that cost nothing, for
  example because a spending limit is used up, does not count.
- A session gets at most 20 errors. The rest wait for the next run.
- Only production counts. An error without a route, a job, a tool or a line of code is left out, because
  there is nothing to look at. The summary of the run says how many there were.

If no error is new or due, no session starts and nothing is spent.

### Where this comes from

- Google's SRE book tells whoever is on call to judge the impact first and to
  [stop the bleeding before looking for the cause](https://sre.google/sre-book/effective-troubleshooting/).
  It also warns that two things at the same time need not have one cause.
- Sentry brings an ignored error back [when it gets much more frequent](https://docs.sentry.io/product/issues/states-triage/),
  and one that was fixed when it happens again.
- Anthropic's own on-call agent [keeps a log of each incident](https://claude.com/blog/ai-ci-cd-on-call)
  and reads it before the next one, and people approve each of its fixes.

## When an error comes back

A fix can miss the cause. So an error that was fixed gets another session if it happens again, but only
if production already ran the code that should have stopped it:

| What the agent did | What production has to run |
| --- | --- |
| Opened a pull request | That pull request, merged |
| Said that something else fixes it | The code that it looked at, and what was merged of the agents' pull requests that were open then, because one of those can be the reason |

If a second merged fix does not stop the error either, an issue "Factory needs help: …" gives
it to the owner. If the owner closes a pull request without merging it, its errors stay settled
until their rows go away.

Nothing watches production right after a deploy, because most errors are too rare to show up again
that soon. The commit of the error says if the fix was live, however long that takes. Production
sends it to Logfire as `service_version`. Without it, no error counts as back.

## What a run shows

[Like every run](runs.md), it ends with a job that says what happened, such as "Decided: Wait and see". The job
before it says whether an agent started: "Started the agent on 1 error", or "No agent started: every error is
settled for now".

The run waits up to 30 minutes for the decisions, but not for the tests or the review of a fix. If the
agent needs longer, the last job says so, and the issue gets the decisions later. The issue links the
session of the agent already while it is at work.

## Operating it

- **See what it would do:** `gh workflow run factory-errors.yml -f dry_run=true`. The run's
  summary starts with the answer: "would start the agent with 3 errors", or "would not start the agent" and
  why. An agent at work, too many open pull requests and switched-off agents count as well, as they are at
  that moment. Then come the settled errors, and last the exact task that a session would get. The
  standing instructions are only linked. The log leaves the task out. A dry run starts nothing and writes nothing on GitHub.
  The summary of a real run looks the same.
- **Look at an error again:** delete its row and its entry in the hidden comment of the issue "Errors from
  production", or delete the issue to start over.
- **Turn it off:** `gh workflow disable factory-errors.yml`.
- **Its key:** `LOGFIRE_GHA_TOKEN`, a Logfire read token, in the GitHub environment
  `factory-logfire`, which only `main` can use. The key can read all text in Logfire, so the agents
  never get it.
