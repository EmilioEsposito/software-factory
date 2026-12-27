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
- [Screenshots](factory_agent.md#screenshots) show a visible change before and after.
- [What the owner says](lessons.md) becomes a test, a check or a rule, once a week.
- [A scorecard](scorecard.md) shows how well the factory does.
- [Risk ratings](risk.md) collect what the factory needs to know before code can merge alone. They only
  observe.

## Next

| What | Why | Needs from the owner |
| --- | --- | --- |
| The scorecard arrives every Monday | Nobody has to remember to look at it | Nothing |
| Upgrades merge once the tests pass and the reviewer approves. The rest still waits for the owner | The switch exists, `FACTORY_AGENT_MERGES`, but is off | A yes, because it is a standing permission |
| The factory picks one of the owner's issues itself, a few times a week | Work goes on when the owner is busy | A yes, after the label has worked on about five issues |

## Later

| What | Wait until |
| --- | --- |
| [The weekly lessons](lessons.md) also learn from what the reviewer catches twice | The owner's comments work as a source |
| Some code changes merge without the owner. [The ratings](risk.md) find out which | The ratings keep ranking trouble above the rest, and the owner says yes |
| The GitHub job reads the worker's keys from 1Password [without a stored token](https://www.1password.dev/brokered-access.md) | It can read vaults, not only Environments. It is a preview for the Business plan |

## Ideas, not decided

- **An AI agent that explores an app like a customer.** It gets a persona and a goal, and looks for bugs
  and subtle UX problems that no test captures. The owner sees the value but has not committed to it.
  The architecture is open, and the owner may have opinions on it, so ask before designing or trying it.
  Claude's suggestions so far: a test copy of the app, a test sign-in, at most five findings that the
  agent could reproduce, and one trial by hand first.
- **Moving keys from 1Password Environments to vaults.** Claude strongly recommends it. The owner has not
  committed to it and wants more discussion first, so don't start on it. Vault items should be editable
  in 1Password's phone app, and each service account would read one small vault. Still open: whether
  editing on a phone works well enough, and whether it changes the line on the laptop under "Not planned".

## Not planned

- **The scripted browser tests again on a schedule.** They mostly repeat what CI does when code changes.
- **Work from strangers' issues or comments.** Their text would steer an agent that can push code.
- **A dashboard.** The scorecard should come to the owner instead.
- **Agents that manage other agents,** such as a planner or a manager. One that works and one that
  reviews is enough for making changes. The worker can start copies of itself, but it stays in charge. The explorer above would only find work.
- **Workers that act as the owner on GitHub.** The owner's account is exempt from the rules that hold
  the bots back.
- **Keys set up without the owner's laptop.** Its passkey prompts prove that the owner approved.
