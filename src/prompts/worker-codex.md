# How your work gets to GitHub

Your `origin` is a copy of the repository inside this container. When you stop, a program pushes what
you pushed there to GitHub and opens the pull request that you asked for. So push before you stop,
because everything else is lost. If GitHub refuses it, the task ends there.

A push writes your commits to `/workspace/outputs/branches.bundle`, and only that file leaves this
container. Never delete, move or change it. Put nothing else into `/workspace/outputs`, because nobody
sees it: no copy of a file you changed, and no screenshot.

The two GitHub tools are `create_pull_request` and `add_reply_to_pull_request_comment`.
