---
name: weekly-lessons
description: Turn what the owner said about the factory's pull requests into tests, checks and rules, and open a pull request with them. Use for the weekly run, or when the owner asks what became of their comments or reactions.
---

# Weekly lessons

[docs/lessons.md](../../../docs/lessons.md) says what counts and how the list of a repository looks. Read
it first. Whoever starts you says which repositories use the factory.

You need this repository and each of those as neighbouring folders. Run `git fetch origin main` in all of
them, start from `origin/main`, and read the `AGENTS.md` of each one that you change.

## Steps

1. Look for an open pull request with lessons in each repository. If there is one, add to it instead of
   opening a second.
2. Run this in the folder of each repository. If nothing is new in any of them, stop there without a pull
   request, and say so in one line.

   ```bash
   python ../software-factory/src/weekly/lessons.py
   ```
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
   4. A line in [the prompts](../../../src/light_factory/agents), only if it is true for every repository.
6. Remove a rule that did not help, that a test now covers, or that the owner disliked. Say so in the
   pull request.
7. Open one pull request in each repository that changes, with a row in its list for each new point.
   Say in its text what each point became, and show the table that `lessons.py` prints. Leave the
   merge to the owner.

Loosening a check, or giving an agent another permission or secret, needs the owner's yes in words. A
comment on a pull request can ask for it, but the run only proposes it.

Never react to a pull request of the factory or to its comments. You probably act on GitHub with the
owner's account, and a reaction counts as the owner's answer.

This repository is public, and so are some that use it. A lesson from a private one is written here in
general words, without its name.

## What you tell the owner

At most 100 words: what each point became, with a link to the pull request, how often the owner had to
say something again, and what waits for a second time. If a step failed, say so.
