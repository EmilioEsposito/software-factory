# Roadmap

What may come next, and what stays out. Claude proposed it on December 26, 2026. The owner has not
approved it as a whole, so an item here is not a go-ahead to build it.

This page is the one to keep current. A [longer version](https://claude.ai/artifact/HwXunw1akPCjgLA69KmoqF)
has the evidence and the costs, and [a second page](https://claude.ai/artifact/QUmUytm1behuVAu3gDsvwj)
proposes how the agents could earn more freedom. Only the owner can open those two, because they
describe private repositories.

## Works now

- [A label gives an issue to the agents](issue_task.md). It has not run on a real issue yet.
- [A scorecard](scorecard.md) shows how well the factory does.

## Next

| What | Why | Needs from the owner |
| --- | --- | --- |
| A script visits each app every day like a customer and sends its public forms. A failure becomes a task | A form can be broken without any error in the logs | A yes to marked test entries in production |
| The scorecard arrives every Monday | Nobody has to remember to look at it | Nothing |
| Upgrades merge once the tests pass and the reviewer approves. The rest still waits for the owner | The switch exists, `FACTORY_AGENT_MERGES`, but is off | A yes, because it is a standing permission |
| The factory picks one of the owner's issues itself, a few times a week | Work goes on when the owner is busy | A yes, after the label has worked on about five issues |

## Later

| What | Wait until |
| --- | --- |
| A mistake that reviewers catch twice becomes a rule or a test | There are more reviews to learn from |
| Small code changes merge without the owner, starting with tests and docs | The scorecard shows which kinds of change need no fix |

## Not planned

- **Work from strangers' issues or comments.** Their text would steer an agent that can push code.
- **A dashboard.** The scorecard should come to the owner instead.
- **More kinds of agents,** such as a planner or a manager. One that works and one that reviews is
  enough.
- **Workers that act as the owner on GitHub.** The owner's account is exempt from the rules that hold
  the bots back.
- **Keys set up without the owner's laptop.** Its passkey prompts prove that the owner approved.
