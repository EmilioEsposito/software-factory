# Roadmap

What may come next, and what stays out. Claude proposed it on December 26, 2026. The owner has not
approved it as a whole, so an item here is not a go-ahead to build it.

This page is the one to keep current. A [longer version](https://claude.ai/artifact/HwXunw1akPCjgLA69KmoqF)
has the evidence and the costs, and [a second page](https://claude.ai/artifact/QUmUytm1behuVAu3gDsvwj)
proposes how the agents could earn more freedom. Only the owner can open those two, because they
describe private repositories.

## The aim

The owner looks only at a high risk, or at a business or judgment call. Everything else rests on proof
that tests and AI reviewers check, because a person who approves everything only stamps it.
[More on that](risk.md#where-a-person-adds-something).

## Works now

- [A label gives an issue to the agents](issue_task.md).
- [The agent triages the errors from production](logfire_investigate.md#what-it-decides): it sees all of
  them, decides what to fix first, and can fix several small ones together.
- [Whatever waits for the owner](needs_help.md) is assigned to them, and a comment `retry` sends it back.
- [Screenshots](factory_agent.md#screenshots) show a visible change before and after.
- [Playwright's command line](factory_agent.md#screenshots) lets the worker click through a page without
  a script.
- [What the owner says](lessons.md) becomes a test, a check or a rule, once a week.
- [A scorecard](scorecard.md) shows how well the factory does, and [a skill](setup.md#7-schedule-the-weekly-skills)
  reports it every week.
- [Risk ratings](risk.md) collect what the factory needs to know before code can merge alone. They only
  observe.

## Next

| What | Why | Needs from the owner |
| --- | --- | --- |
| Upgrades merge once the tests pass and the reviewer approves. The rest still waits for the owner | The switch exists, `FACTORY_AGENT_MERGES`, but is off | A yes, because it is a standing permission |
| The factory picks one of the owner's issues itself, a few times a week | Work goes on when the owner is busy | A yes, after the label has worked on about five issues |

## Later

| What | Wait until |
| --- | --- |
| [The weekly lessons](lessons.md) also learn from what the reviewer catches twice | The owner's comments work as a source |
| [Context7](factory_agent.md#looking-up-documentation) stays, or goes | About ten pull requests in a repository that turned it on |
| Some code changes merge without the owner. [The ratings](risk.md) find out which | The ratings keep ranking trouble above the rest, and the owner says yes |
| The GitHub job reads the worker's keys from 1Password [without a stored token](https://www.1password.dev/brokered-access.md) | It can read vaults, not only Environments. It is a preview for the Business plan |

## Ideas, not decided

- **An AI agent that explores an app like a customer.** It gets a persona and a goal, and looks for bugs
  and subtle UX problems that no test captures. The owner sees the value but has not committed to it.
  The architecture is open, and the owner may have opinions on it, so ask before designing or trying it.
  Claude's suggestions so far: a test copy of the app, a test sign-in, at most five findings that the
  agent could reproduce, and one trial by hand first.
- **The factory's own agents do the weekly learning.** The owner's idea, and not decided. Today a scheduled
  coding agent follows [a skill](setup.md#7-schedule-the-weekly-skills), which is good enough for now, and the
  schedule stays a thin wrapper. What each part reads and writes points to a design:

  | State | Read or written | Who can already do that |
  | --- | --- | --- |
  | The owner's comments and reactions | Read | `lessons.py`, in a job without AI |
  | Tests and lint rules of a repository | Written | The worker |
  | The list of lessons, `worker.md` and `reviewer.md` | Read and written | Not the worker: the program refuses changes in `.github`. Allowing these files, always with the owner's approval, needs the owner's yes |
  | The prompts and programs here | Written | Nobody: the bots of a repository have no access here. The run could only propose it to the owner |
  | Run logs, older reports and ratings | Read and written | A job can read the logs. The reports need a private place that lasts |

  So Claude suggests one more workflow like [the one for errors](logfire_investigate.md): `lessons.py` finds
  what is new, the worker gets it as a task with the skill, and the reviewer and the owner see the pull
  request. That needs no third bot and no other kind of agent. The report can stay a scheduled skill.
- **Moving keys from 1Password Environments to vaults.** Claude strongly recommends it. The owner has not
  committed to it and wants more discussion first, so don't start on it. Vault items should be editable
  in 1Password's phone app, and each service account would read one small vault. Still open: whether
  editing on a phone works well enough, and whether it changes the line on the laptop under "Not planned".
- **A Slack bot for the factory.** The owner's idea, and not decided. Claude suggests two steps:
  1. One bot, "Software Factory", posts when an error check has finished, also when the decision is to wait, and
     when something needs a person. The worker writes the text and the factory's code sends it, so the
     worker holds no key for Slack.
  2. Later, the owner starts a run from Slack. That needs a small receiver that is always on, and a check on
     who may start one.

## Not planned

- **The scripted browser tests again on a schedule.** They mostly repeat what CI does when code changes.
- **Work from strangers' issues or comments.** Their text would steer an agent that can push code.
- **A dashboard.** The scorecard should come to the owner instead.
- **Agents that manage other agents,** such as a planner or a manager. One that works and one that
  reviews is enough for making changes. The worker can start subagents, but it stays in charge. The explorer above would only find work.
- **Workers that act as the owner on GitHub.** The owner's account is exempt from the rules that hold
  the bots back.
- **Keys set up without the owner's laptop.** Its passkey prompts prove that the owner approved.
