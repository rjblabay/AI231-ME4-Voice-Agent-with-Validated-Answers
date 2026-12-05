#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
set -a
source "${XDG_CONFIG_HOME:-$HOME/.config}/full-duplex-agent/onit_voice_agent.env"
set +a
export ME3_FILE_WORKSPACE="$project_root/data/onit/data"
export ME3_AGENT_DATA="$project_root/data/onit/data"
export PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
export ME4_ONIT_CONFIG="$project_root/me4_onit.yaml"
export PYTHONPATH="$project_root"
cd "$project_root"
if [ "$#" -eq 0 ]; then
  if [ -z "${AUDIO_INPUT_SOURCE:-}" ] || [ -z "${AUDIO_OUTPUT_SINK:-}" ]; then
    echo "Audio devices are not configured. Run: bash scripts/configure.sh" >&2
    exit 2
  fi
  set -- --source "$AUDIO_INPUT_SOURCE" --sink "$AUDIO_OUTPUT_SINK"
fi
exec "$project_root/.venv-onit/bin/python" -m app.live_voice "$@"
