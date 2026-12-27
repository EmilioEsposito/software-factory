# What the owner says becomes a lesson

The owner reacts to a pull request of the factory, or writes on it. Once a week a coding agent turns
what is new into tests, checks and rules, and opens one pull request with them. The owner approves
that one like any other. The aim is that the owner never has to say the same thing twice.

## What counts

| The owner | It means |
| --- | --- |
| 👍 | Good |
| 👎 | Not good, or it caused trouble later |
| No reaction | Not sure, or not looked at. It counts neither way, and nobody asks again |
| Writes something | Praise, a nit or a critique. It counts wherever it is: on the pull request, on a line of the change, or with a review |
| Closes it without merging, or pushes a commit to it | A signal without words |

The owner only writes. One comment can hold praise, a nit and a critique at once, and the weekly run
takes it apart.

[lessons.py](../src/weekly/lessons.py) lists what is new. It changes nothing and uses no AI:

```bash
python ../software-factory/src/weekly/lessons.py
```

It reads only the factory's own pull requests, and leaves out what Claude Code signed, because a
session can write with the owner's account. A coding agent can also close or push with that account, so
read why it happened before you learn from a signal.

## The list

Each repository keeps its own list in `.github/software-factory/lessons.md`. It is a record, and no
agent of the factory reads it, so it can grow. Each point gets a row of its own, so a comment that makes
three points gets three rows with the same link. A signal gets one.

```markdown
| When | Kind | What the owner said | What it became | Said before |
| --- | --- | --- | --- | --- |
| [2026-01-05](https://github.com/o/r/pull/9#issuecomment-1) | critique | Show the page before and after | A check: the reviewer asks for screenshots | no |
```

- **When:** the date, with the link that `lessons.py` printed. The link is how it knows that a comment
  is not new, so copy it as it is. One row is enough for that, so leave out no point of the comment.
- **Kind:** `praise`, `nit`, `critique` or `signal`.
- **What it became:** the test, check or rule, or `Waits` or `Nothing`, with the reason.
- **Said before:** `no`, or the date of the row that already said it.

## The weekly run

[The skill weekly-lessons](../.claude/skills/weekly-lessons/SKILL.md) has the steps, for Claude Code and
for Codex. [Schedule it once a week](setup.md#7-schedule-the-weekly-skills), or ask for it at any time.
In short: a clear request becomes a change now, a vague one waits for a second time, a test comes
before a rule, and a rule that does not help goes away.

## If it works

`lessons.py` prints a table by month: the reactions, the points of each kind, and **how often the
owner had to say something again**. That last number should go toward zero. More nits and fewer
critiques is a good sign too. With a few pull requests a month, read the comments and not the numbers.
