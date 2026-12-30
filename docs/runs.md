# What a run says

Every run of the factory ends with a job that is named after what happened, so nobody has to know which
step to open. It has one step, "What happened", with the rest:

| Workflow | The name of the last job, for example | Its text |
| --- | --- | --- |
| factory-errors | "Decided: Wait and see", or "Nothing to decide" | Each decision with its reason, and links to the agent's session, its run and the issue with all decisions |
| factory-agent-task | "#12 waits for the owner", "#12 waits for the owner, and nobody has reviewed it", "Merged #12" or "The agents stopped before it was done" | The task, why it ended like this, and links to the worker's session and the pull request |
| factory-dependencies | "Merged #12", "Nothing to update" or "Started the agent: Upgrade x to 2" | What changed, what was not updated and why, and the agent's run |
| factory-issues | "Started the agent on issue #7", or "No agent started for issue #7" | The agent's run, or why there is none |

The reason is GitHub's phone app. It shows neither the title nor the summary of a run, but the title of the newest
commit, the names of the jobs, and their logs. On the web, the summary of the run has the same text.

Everybody can read all of this in a public repository. So about an error from production it says no more than
the issue "Errors from production". Only the owner can open a session, where the agent explains itself.

The phone app can also notify you when a run has ended, if you switch that on in its settings.

## For who changes this

A program calls `github.tell` with the result and the text, and its job passes both on. The job `result` is
the same in each workflow, except for the jobs that it asks. It always runs, because GitHub shows the
code of a name in place of the name if the job is skipped.
