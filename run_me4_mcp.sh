#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"
set -a
source "${XDG_CONFIG_HOME:-$HOME/.config}/full-duplex-agent/onit_voice_agent.env"
set +a
export ME3_FILE_WORKSPACE="$project_dir/data/onit/data"
export ME3_AGENT_DATA="$project_dir/data/onit/data"
"$project_dir/.venv-onit/bin/python" -m app.task_engine worker &
worker_pid=$!
"$project_dir/.venv-onit/bin/python" -m app.collections worker &
indexer_pid=$!
"$project_dir/.venv-onit/bin/fastmcp" run app/mcp/spotify_server.py:mcp --transport http --host 127.0.0.1 --port 8770 --no-banner &
spotify_pid=$!
"$project_dir/.venv-onit/bin/fastmcp" run app/mcp/telegram_server.py:mcp --transport http --host 127.0.0.1 --port 8771 --no-banner &
telegram_pid=$!
trap 'kill "$worker_pid" "$indexer_pid" "$spotify_pid" "$telegram_pid" 2>/dev/null || true' EXIT
"$project_dir/.venv-onit/bin/fastmcp" run me4_github_mcp.py:mcp --transport http --host 127.0.0.1 --port 8796 --no-banner
