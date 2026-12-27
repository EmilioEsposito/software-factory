"""What `worker_mcps` in a repository's settings can add for the worker, on Claude and on Codex."""

# Each server, and the tools that the worker may use. They only read. The platform calls them, so the
# container cannot reach their hosts.
MCPS = {
    "context7": ("https://mcp.context7.com/mcp", "resolve-library-id", "query-docs"),
}
# The platform adds these to the calls, and the container has no stand-in.
MCP_KEYS = {"context7": "CONTEXT7_API_KEY"}
