# Prepare

```bash
cd /workspace/example
git fetch origin main:refs/remotes/origin/main
[ -f /tmp/example-settings.sh ] || bash .github/software-factory/container.sh
. /tmp/example-settings.sh
```

The first command tells Git what `origin/main` is, so that your change can be compared with it. The
script installs the packages and starts a test database. The settings hold for one shell, so repeat
the last line in each new one. If a step fails, read the script and do what is needed.

# Test

- Run the tests that cover your change with `uv run pytest -q <test files>` or
  `pnpm --filter web test`. All tests run again on the pull request.
- After your last edit, repeat them and run `uv run ruff check`.
