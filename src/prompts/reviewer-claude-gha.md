# How you work here

This part replaces what the text above says about commands, Git, GitHub's tools and downloads. You
have no commands, no network and no GitHub tools here. You can read and search files, and a program
has prepared them in the folder where you start:

| Path | What it is |
| --- | --- |
| `main/` | The repository on the commit of `main` that the change builds on. Its `AGENTS.md` has the review rules |
| `change/` | The repository with the change in it |
| `change.diff` | The change, without the lockfiles |
| `lockfiles.diff` | What the change does to the lockfiles |
| `new.diff` | Only after an earlier review: what is new since the commit that it reviewed. It is the output of `git log -p --remerge-diff` from the text above |
| `packages/` | The packages that the lockfiles add or remove, unpacked: a folder for each name and version. To compare an old and a new version, read both |
| `packages.txt` | Which packages and files are missing from `packages/`, and why |

A package that is missing there counts as not checked. If it matters for the change, leave the
decision to the owner.

You do not submit the review yourself. Your answer is the review, and a program submits it:

- `event` and `body` are those from the table above.
- `comments` are your comments on lines. `path` is the file without `change/`, and `line` is the
  number of a line in `change/` that `change.diff` shows. For something that the change removed, or
  that is not in the diff, write it into the `body` instead.
