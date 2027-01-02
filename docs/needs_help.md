# When the factory needs you

Whatever waits for you is assigned to you, and nothing else of the factory is:

| What | How you hear of it | It stops being assigned when |
| --- | --- | --- |
| A pull request that you have to decide about | A comment that names you, a review request, and the assignment | You merge or close it, or the agents work on it again |
| An issue "Factory needs help: …", if there is no pull request | The issue names you, and the assignment | You answer it, or it is settled |

**Open means that it waits for you, and closed means that it does not.** Each stuck thing has an issue of
its own, which closes itself once a later run settles it. The same reason is written only once, so you
hear again only if something new goes wrong, or if your answer did not help.

## How to answer

Each issue lists what you can do. All of it works in GitHub's phone app:

| What is stuck | What a comment `retry` does | Without you |
| --- | --- | --- |
| A task of the agents | Starts it again, with whatever you write after `retry` | Nothing happens. Only a check of the errors from production is tried again at its next time |
| An error from production that only its text in Logfire can explain | Gives it back to the agents, with what you saw | The agents leave it alone |
| A security update | Runs the check again now | The check runs again every 4 hours |
| A security fix in a file that steers agents or CI, such as a lockfile in `.claude` | Nothing: update it yourself, or ask a coding agent of yours | It stays open |
| Malware in a package | Nothing: remove it, and replace the keys that it could read. The issue lists the steps | It stays open until `main` no longer has the package |
| New errors, because the agents have five pull requests open | Nothing: merge or close one of them | They wait |
| Something that failed after a merge, such as the deploy | Nothing, because the change is on `main` already. Look at what failed | Nobody looks into it |

If you do not care about it any more, close the issue. "Ask Claude" opens a session that explains what went
wrong. It starts when you send its message, and changes nothing until you ask.

Only the owner's `retry` counts, because the text becomes the agents' instructions and in a public
repository anybody can comment. It has to be the first word. Everybody who can see the repository can read
what you write.

## Why the run does not fail

A run of the factory belongs to the newest commit on `main`, although it says nothing about that commit.
Some platforms deploy a commit only once all its runs have passed. Railway does with "Wait for CI", and one
failed run is enough to skip the deploy. So a run that stopped and told you why counts as passed, and GitHub
shows it in green. Its summary says "Stopped" and why.

A run still fails if the issue could not be opened, or if something broke before the agents or the update had
their turn. It also fails if somebody changed the plan of an update on its way, because then a deploy should
wait.

A deploy still waits until the runs on its commit are over, and Railway skips it after two hours.

## Getting it on your phone

The app sends a push only for some events, and you choose them: **Profile, Settings, Notifications** (on
Android: **Configure Notifications**). Turn on **direct mentions** and **assignments**. Check **Working
hours** there too, because outside of them nothing arrives. GitHub sends no push for an ordinary comment,
so each request of the factory also names you.

[Assigned to you, in all repositories](https://github.com/issues/assigned) is the list of what waits.
Something that a person or another tool assigned to you is there as well.

## Who gets asked

The `owner` in [the settings](setup.md#settings), who is also the only one that the agents listen to. If the
settings cannot be read, it is the person who owns `*` in `.github/CODEOWNERS`. Nobody else is asked:
a contributor cannot decide, and a stranger may have contributed.

## Setting it up

[factory-issues.yml](../example/.github/workflows/factory-issues.yml) has to start on `issue_comment`, as in the
example. The code is in [needs_help.py](../src/shared/needs_help.py) and [issues.py](../src/triggers/issues.py).
