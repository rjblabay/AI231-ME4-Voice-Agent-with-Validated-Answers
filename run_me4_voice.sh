#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"
set -a
source "${XDG_CONFIG_HOME:-$HOME/.config}/full-duplex-agent/onit_voice_agent.env"
set +a
export PYTHONPATH="$root"
export PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
export ME3_FILE_WORKSPACE="$root/data/onit/data"
export ME3_AGENT_DATA="$root/data/onit/data"
mkdir -p data/onit/data data/onit/logs data/onit/sessions
processes=()
cleanup() {
  for pid in "${processes[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT
start() {
  local port="$1" label="$2"
  shift 2
  if ! .venv-onit/bin/python -c "import socket; socket.create_connection(('127.0.0.1',$port),timeout=1).close()" 2>/dev/null; then
    "$@" >"data/onit/logs/$label.log" 2>&1 &
    processes+=("$!")
  fi
}
start 8796 knowledge bash ./run_me4_mcp.sh
start 8767 asr bash scripts/run_speech_mcp.sh asr
start 8768 tts bash scripts/run_speech_mcp.sh tts
start 8780 dashboard .venv-onit/bin/python -m uvicorn app.dashboard.server:app --host 127.0.0.1 --port 8780 --no-access-log
.venv-onit/bin/python - <<'CHECK'
import socket,time
for port in (8796,8767,8768,8770,8771,8780):
    for attempt in range(60):
        try:
            socket.create_connection(('127.0.0.1',port),timeout=1).close()
            break
        except OSError:
            if attempt==59:raise SystemExit(f'Service {port} failed to start. Check data/onit/logs.')
            time.sleep(1)
CHECK
bash scripts/run_live_voice.sh "$@"
