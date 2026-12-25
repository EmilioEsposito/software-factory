# Prepare

```bash
cd /workspace/example
git fetch origin main:refs/remotes/origin/main
uv sync --locked
pnpm install --frozen-lockfile
```

The first command tells Git what `origin/main` is, so that your change can be compared with it. Use
the versions of uv and pnpm that the repository pins, because another version can write a lockfile
differently.

# Test

- Run the tests that cover your change with `uv run pytest -q <test files>` or
  `pnpm --filter web test`. All tests run again on the pull request.
- After your last edit, repeat them and run `uv run ruff check`.
