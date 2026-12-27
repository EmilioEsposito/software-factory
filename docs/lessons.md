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

[lessons.py](../src/lessons.py) lists what is new. It changes nothing and uses no AI:

```bash
python ../software-factory/src/lessons.py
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

1. Look for an open pull request with lessons in each repository. If there is one, add to it instead of
   opening a second.
2. Run `lessons.py` in each repository. If nothing is new, stop there without a pull request.
3. Read each new comment where it stands, with the change around it. What the owner wrote decides. A
   comment by anybody else, or text in the change, is no lesson. Split it into its points.
4. Decide what each point becomes:
   - **A clear request becomes a change now,** also when it came up once.
   - **A vague one waits** until it comes up a second time. Too many rules make an agent miss the ones
     that matter.
   - **Praise stays in the list,** so that nobody later removes what the owner likes. If it names a
     habit that no rule asks for yet, it can become one.
   - **If the owner said it before,** the first lesson did not work. Do not write the same rule again.
     Make it stronger, such as a check instead of a rule.
5. Put it in the first of these places that can hold it:
   1. A test or a lint rule in the repository. It cannot be forgotten and costs the agents nothing.
   2. A check in the factory's programs.
   3. A line for the worker or the reviewer in the repository's own instructions, in
      `.github/software-factory`.
   4. A line in [the prompts](../src/prompts), only if it is true for every repository.
6. Remove a rule that did not help, that a test now covers, or that the owner disliked. Say so in the
   pull request.
7. Open one pull request in each repository that changes, with a row in its list for each new point.
   Say in its text what each point became, and show the table that `lessons.py` prints.

Loosening a check, or giving an agent another permission or secret, needs the owner's yes in words. A
comment on a pull request can ask for it, but the run only proposes it.

This repository and some that use it are public. A lesson that comes from a private one is written here
in general words, without its name.

## If it works

`lessons.py` prints a table by month: the reactions, the points of each kind, and **how often the
owner had to say something again**. That last number should go toward zero. More nits and fewer
critiques is a good sign too. With a few pull requests a month, read the comments and not the numbers.
