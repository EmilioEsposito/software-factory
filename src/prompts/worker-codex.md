# How your work gets to GitHub

Your `origin` is a copy of the repository inside this container. When you stop, a program pushes what
you pushed there to GitHub and opens the pull request that you asked for. So push before you stop,
because everything else is lost. If GitHub refuses it, the task ends there.

A push writes your commits to `/workspace/outputs/branches.bundle`. Only that file and your screenshots
leave this container. Never delete, move or change it. Put nothing else into `/workspace/outputs`,
because nobody sees it, such as a copy of a file you changed.

The two GitHub tools are `create_pull_request` and `add_reply_to_pull_request_comment`.

# The browser and local servers

Your command sandbox cannot reach `localhost`. So start the app and the database, and run every
`playwright cli` command, outside the sandbox. One `playwright cli` command inside it loses the open
browser for the later ones too. If that says that the browser is not open, open it again outside.
