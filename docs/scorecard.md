# How well the factory does

[scorecard.py](../src/weekly/scorecard.py) reads what GitHub already has about the pull requests of the
factory, and prints a report. It stores nothing and uses no AI. Run it in the folder of a repository
that uses the factory, with a clone of this one beside it. It takes less than a minute.

```bash
git fetch origin main
python ../software-factory/src/weekly/scorecard.py
```

`--json` prints the same facts for another program. GitHub deletes the log of a run after 90 days,
and with it the cost, so keep a copy of that if you want to compare over a longer time.

The report can name things from a private repository. Do not put it into a public one.

`--ratings <file>` adds [what an AI guessed about the risk](risk.md) of each change.

## What it measures

| Measure | What counts | What it cannot show |
| --- | --- | --- |
| Merged cleanly | The reviewer approved it, one run was enough, and the owner's account added no commit | If anybody read it closely |
| Went back to the worker | Each time that a check, a test or the reviewer found something | Whether that was a mistake or a good question |
| Found something before the merge | How often the program, the tests or the reviewer sent a change back, and how often the owner gave a 👎 | What nobody found, and what the owner found without a 👎 |
| Waited for the owner | From the factory's last comment to the merge | If the owner was asleep |
| Failed on main after the merge | A workflow that failed for that commit, or a deploy from `deploys` in the settings | The reason. It can be something else that broke at the same time |
| Changed again within 14 days | A later commit that rewrote or removed one of its lines. A title such as "Fix …" or "Revert …" is counted as a repair | The reason, so read those commits. A repair in another place does not show |
| Cost | What each run printed. A reviewer on a Claude plan counts apart, because nobody pays that | A review on Codex for which OpenAI gave no price |
| Proof | The words that [the worker's instructions](../src/light_factory/agents/worker/prompt.md) ask for | If the proof is any good. The reviewer judges that |

A run that stopped has one of two labels. "The factory broke" means a mistake in this code or in a
service that it uses, and says nothing about the agents. "Stopped early" is everything else.

The report gives counts and no percentages, because with a few pull requests one more would move a
percentage a lot. It has no single score either: a factory that asks for nothing and one that breaks
things can have the same average.

Work by a coding agent that uses the owner's account looks like the owner's.

## The question for the owner

One thing is not on GitHub: whether the owner found the change good. So the comment that hands over an
approved change asks **"How was this one?"**

- 👍: good.
- 👎: not good, or it caused trouble later. This counts more than a 👍, so you can add it at any time.
- No reaction: the owner is not sure, or did not look. That counts neither way, and nobody asks again.
  A guess would be worse than none.

The reaction can be on that comment or on the pull request itself. Nothing waits for it, because a
security fix must not. Only the owner's own reaction counts. Until December 26, 2026, the question was
"Could this have merged without you?", and its answers count here too.

To say why, the owner writes an ordinary comment, anywhere on the pull request, also
on a line or with a review. The report lists them, and [a weekly run](lessons.md) turns them into tests,
checks and rules. It leaves out comments that Claude Code signed, because a session can write with the
owner's account.

## What it is for

The table "Each kind of change" puts these together. The files decide the kind, not the title. It
is the evidence for letting one kind merge without the owner, or for taking that back. The program
decides nothing: that stays in [`CODEOWNERS`](setup.md) and in
[checks.py](../src/light_factory/checks.py), and changing those needs the owner's yes.
