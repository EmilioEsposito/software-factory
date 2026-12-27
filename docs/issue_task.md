# A task from an issue

Put the label `factory` on one of your issues, and [this workflow](../.github/workflows/factory-issues.yml)
gives it to the [factory agent](factory_agent.md). It works from a phone too. The workflow answers on
the issue and takes the label off, so adding it again is a new try. It costs what any task costs.

The run ends with a pull request, which closes the issue when it is merged, or names what is left.
If the agent cannot do it, or you have to decide something first, an issue "Factory needs help: …" has
the reason, and [you can answer there](needs_help.md).

## Which issues count

Only one that the owner wrote, and only when the owner adds the label. The text of the issue becomes
the agent's instructions, and in a public repository anybody can open an issue. For somebody else's
idea, write in an issue of your own what should happen.

The agent gets the title and the text as they were when you added the label. It does not get the
comments, because anybody can write those, or any images. So put what matters into the text.

It is like a task that you start by hand: several wait for each other, and it does not matter how
many pull requests are open.

## Setting it up

Copy [factory-issues.yml](../example/.github/workflows/factory-issues.yml), and create the label:

```bash
gh label create factory --description "Give this issue to the software factory"
```

To turn it off: `gh workflow disable factory-issues.yml`.
