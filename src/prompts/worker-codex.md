# How your work gets to GitHub

Your `origin` is a copy of the repository inside this container. When you stop, a program pushes what
you pushed there to GitHub and opens the pull request that you asked for. So push before you stop,
because everything else is lost. If GitHub refuses it, the task ends there.

The two GitHub tools are `create_pull_request` and `add_reply_to_pull_request_comment`.
