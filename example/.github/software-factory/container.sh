#!/bin/bash
# Prepares a cloud container for work on this repository. It can run again at any time. If it worked,
# the settings for each shell are in /tmp/example-settings.sh.
set -euo pipefail
cd "$(dirname "$0")/../.."
settings=/tmp/example-settings.sh
rm -f "$settings"

# The versions that this repository pins. Another one can write a lockfile differently.
python3 -m venv /tmp/example-tools
/tmp/example-tools/bin/pip install --quiet "uv==0.13.9"
export PATH="/tmp/example-tools/bin:$PATH" UV_CACHE_DIR=/tmp/example-cache/uv
npm install --silent --global "$(node -p 'require("./package.json").packageManager')"

service postgresql start
su postgres -c "psql -qc \"ALTER ROLE postgres PASSWORD 'postgres'\""

uv sync --locked
pnpm install --frozen-lockfile

cat > "$settings" <<ENV
export PATH=$PATH UV_CACHE_DIR=$UV_CACHE_DIR
export DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres
ENV
