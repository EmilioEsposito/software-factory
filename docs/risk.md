# Learning which changes can merge alone

The goal is that some code changes merge without the owner. Nobody can say up front which ones are safe
enough, so the factory learns it: an AI guesses how risky each change is, and later the guess is
compared with what happened. "Low risk" is then a line that the data shows, not a list that somebody
wrote.

**Nothing merges because of this.** No workflow runs it. What waits for the owner stays in
`CODEOWNERS`, [checks.py](../src/light_factory/checks.py) and `FACTORY_AGENT_MERGES`.

```mermaid
flowchart LR
  change([A change]) --> guess[<b>Guess</b><br>an AI that sees only the change<br>says what could go wrong]
  change --> end1[<b>What happened</b><br>review, owner's answer,<br>repairs, failures on main]
  guess --> compare{{Compare}}
  end1 --> compare
  compare -- a wrong guess --> lesson[<b>Lesson</b><br>one line in the criteria]
  lesson --> guess
```

## Where a person adds something

A person is not the safe default. The faults that the first trial knew of were found by reviewers that
are AIs, or by use. A busy owner who has to approve everything ends up as a rubber stamp, who carries
the blame and catches nothing. So the aim is few looks that count, for two kinds of change:

- **A high risk,** where being wrong is expensive or cannot be undone.
- **A business or judgment call.** Each rating has to name that question (`decision`), or say that there
  is none. "Is this correct?" does not count.

Everything else should rest on proof, on tests and on reviewers, and get better when one of them misses
something. The scorecard counts who found something before the merge: the program, the tests, the
reviewer or the owner.

## One round

Run it in the folder of a repository that uses the factory, with a clone of this one beside it. Keep
`ratings.json` in a private place, because it describes the code.

```bash
git fetch origin main
python ../software-factory/src/weekly/scorecard.py --json > facts.json
python ../software-factory/src/weekly/risk.py prepare facts.json ratings.json cases
```

That writes one file for each change that the current criteria have not rated, into `cases/1` and
`cases/2`. Give each folder to a new session of an AI, with nothing but this task: "Read `criteria.md`
in this folder, and answer it for each other file here. Judge each one alone. Read nothing outside this
folder. Write `answers.json`, which maps each file's name without `.md` to its answer." Then:

```bash
python ../software-factory/src/weekly/risk.py save ratings.json cases
python ../software-factory/src/weekly/scorecard.py --ratings ratings.json
```

The [scorecard](scorecard.md) then has a section with the ratings, the riskiest first. GitHub keeps
every change, so nothing is lost when a round is late.

### Why the AI must not see more

- **Not how it ended.** Otherwise it repeats the end instead of guessing it. So the files have no
  number, no reviews and no later commits, and two versions of one change go into different folders.
  The session that ran the round knows the ends, so it must not rate.
- **Not the owner either, before answering.** The report hides a rating while the owner has not
  reacted and the end is not known, because the rating could steer the answer.

One leak remains: an author can edit the text of a pull request after the review.

## What counts as an end

| End | Comes from |
| --- | --- |
| The reviewer found a fault | A version that the reviewer sent back. It is the best source at first, because it needs no waiting |
| The owner's 👎 | The question under the change |
| Repaired later, or something failed on main | The scorecard. Both are hints, so read them before you learn from them |
| Fine | 14 days without any of these. The owner's 👍 alone is not enough: it says that the change looked good, not that it holds up |

"Trouble ranked above fine" takes each pair of a change with trouble and one without, and counts how
often the first got the higher chance. All of them would be perfect, and half is what guessing gets.

## How the criteria learn

The criteria are in [the rater's prompt](../src/light_factory/agents/risk_rater/prompt.md), and the last part of it is a list of lessons.

1. Take the guesses that were most wrong: a low chance with trouble, or a high one that turned out fine.
2. Ask what the AI could have seen in the change itself. If it could not have known, there is no lesson.
3. Write one general line. This repository is public, so name no change.
4. Rate everything again. `prepare` does that by itself, because edited criteria get a new name.
5. Keep the line only if the ranking gets better, also on changes that did not lead to it. Otherwise
   take it out.

## What the first trial showed

On December 26, 2026, Claude Opus 5.6 rated 49 versions of past changes from two repositories: the
16 that the agents had made until then, and 33 others. Eleven had a known fault.

| | Trouble ranked above fine | By the number of changed lines alone |
| --- | --- | --- |
| First criteria, without lessons | 116 of 168 pairs | 94 of 168 |
| The same criteria, on 14 other changes | 35.5 of 40 | 35 of 40 |
| With two lessons, on those 14 | 40 of 40 | 35 of 40 |

- **The guess in words was better than the number.** For one change, the AI described the very fault
  that the reviewer had found, and still gave it a chance of 11. That led to the first lesson. It did
  not cure that change: rated again, it got 17.
- **A new version of a package is not the easy case.** Two of the missed faults came with a few changed
  lines, and sat in how the new package behaves. The second lesson only makes the AI careful there. It gives 40 both
  before and after the fix, because it cannot see inside the package. The reviewer can.
- **Size says a lot.** Of the 158 older pull requests with at most 400 changed lines, 9 were touched
  within 14 days by a commit that sounds like a repair. Of the 189 larger ones, 39 were. Part of that is
  only that more lines are easier to hit.

**What it cannot show:** that any kind of change is safe. Eleven faults are few, four of them are
comments by another AI, and "fine" for the older changes means only that no repair was found. The
agents' own changes were days old. Ratings also vary: the same AI can give another number tomorrow. The pairs leave out four of the agents' changes that were closed
and made again, because nobody knows how they would have ended.

## What others do

- [Vercel](https://vercel.com/blog/58-percent-of-prs-in-our-largest-monorepo-merge-without-human-review)
  let an AI label each pull request for weeks before a label had any effect. Then 671 of those labeled
  low merged without a review, and none was reverted. Each wrong label goes into its test set. Sensitive
  files and very large changes always need a person, whatever the AI says.
- [Anthropic](https://claude.dev/blog/solving-code-review-at-anthropic/) turns each incident into a case
  that its reviewer is tested on, and keeps an edit only if the score goes up. A change to code that is
  listed as sensitive always needs a person.
- [Meta](https://arxiv.org/abs/2410.06351) trained a model on past changes that caused incidents. It
  ranks changes by risk, and people pick how much of the top to hold back. That is the idea behind using
  a chance instead of "low" and "high" here.

## Before a rating may open anything

That needs the owner's yes, and more than a good ranking. The text of a change can talk to the AI that
rates it, so a rating could only ever shorten the wait for files that fixed rules already allow. It may
add a reason to wait at any time.
