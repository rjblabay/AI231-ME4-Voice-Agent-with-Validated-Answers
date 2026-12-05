#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
set -a
source "${XDG_CONFIG_HOME:-$HOME/.config}/full-duplex-agent/onit_voice_agent.env"
set +a
export ME3_FILE_WORKSPACE="$project_root/data/onit/data"
export ME3_AGENT_DATA="$project_root/data/onit/data"
export PYTHONPATH="$project_root"
cd "$project_root"
case "${1:-}" in
  task) exec "$project_root/.venv-onit/bin/fastmcp" run app/mcp/task_server.py:mcp --transport http --host 127.0.0.1 --port 8766 --no-banner ;;
  spotify) exec "$project_root/.venv-onit/bin/fastmcp" run app/mcp/spotify_server.py:mcp --transport http --host 127.0.0.1 --port 8770 --no-banner ;;
  telegram) exec "$project_root/.venv-onit/bin/fastmcp" run app/mcp/telegram_server.py:mcp --transport http --host 127.0.0.1 --port 8771 --no-banner ;;
  asr) exec "$project_root/.venv-onit/bin/fastmcp" run app/mcp/asr_server.py:mcp --transport http --host 127.0.0.1 --port 8767 --no-banner ;;
  tts) exec "$project_root/.venv-onit/bin/fastmcp" run app/mcp/tts_server.py:mcp --transport http --host 127.0.0.1 --port 8768 --no-banner ;;
  *) echo 'usage: bash scripts/run_speech_mcp.sh task|asr|tts|spotify|telegram' >&2; exit 2 ;;
esac
