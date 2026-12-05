#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
non_interactive=0
skip_system=0
skip_spotifyd=0
for argument in "$@"; do
  case "$argument" in
    --non-interactive) non_interactive=1 ;;
    --skip-system) skip_system=1 ;;
    --skip-spotifyd) skip_spotifyd=1 ;;
    *) echo "Unknown option: $argument" >&2; exit 2 ;;
  esac
done

case "$(uname -s)-$(uname -m)" in
  Linux-aarch64|Linux-arm64) ;;
  *) echo "This installer supports 64-bit Raspberry Pi OS on ARM64." >&2; exit 2 ;;
esac

if [ "$skip_system" -eq 0 ]; then
  if [ "$(id -u)" -eq 0 ]; then
    elevate=()
  elif command -v sudo >/dev/null; then
    elevate=(sudo)
  else
    echo "sudo is required to install Raspberry Pi OS packages." >&2
    exit 2
  fi
  "${elevate[@]}" apt-get update
  "${elevate[@]}" apt-get install -y ca-certificates curl git python3 python3-venv pipewire-bin wireplumber libpipewire-0.3-modules tesseract-ocr tesseract-ocr-eng
fi

python3 - <<'PY'
import sys
if sys.version_info[:2] not in {(3, 12), (3, 13)}:
    raise SystemExit("Python 3.12 or 3.13 is required")
PY

cd "$project_root"
python3 -m venv .venv-onit
.venv-onit/bin/python -m pip install --only-binary=:all: pip==26.2.0 setuptools==84.1.0 wheel==0.46.2
.venv-onit/bin/python -m pip install --only-binary=:all: -r requirements.lock

onit_commit="8b35f01ff8ab3aee1636f557ff1f3813c3d8c368"
if [ ! -d third_party/onit/.git ]; then
  mkdir -p third_party
  git clone --filter=blob:none https://github.com/sibyl-oracles/onit.git third_party/onit
  git -C third_party/onit checkout --detach "$onit_commit"
fi
if [ "$(git -C third_party/onit rev-parse HEAD)" != "$onit_commit" ]; then
  echo "third_party/onit exists at an unexpected revision; move it aside and rerun." >&2
  exit 2
fi
if git -C third_party/onit apply --check "$project_root/patches/onit-fastmcp-4.2.3-compat.patch" 2>/dev/null; then
  git -C third_party/onit apply "$project_root/patches/onit-fastmcp-4.2.3-compat.patch"
elif ! git -C third_party/onit apply --reverse --check "$project_root/patches/onit-fastmcp-4.2.3-compat.patch" 2>/dev/null; then
  echo "The pinned OnIt compatibility patch cannot be applied cleanly." >&2
  exit 2
fi
.venv-onit/bin/python -m pip install --no-deps --no-build-isolation -e third_party/onit
.venv-onit/bin/python -m pip install --no-deps --no-build-isolation -e .

mkdir -p models data/onit/data data/onit/logs data/onit/sessions
.venv-onit/bin/python - <<'CONFIG'
from pathlib import Path
import yaml
root=Path.cwd()
target=root/'me4_onit.yaml'
if not target.exists():
    config=yaml.safe_load((root/'me4_onit.example.yaml').read_text())
    config['data_path']=str(root/'data/onit/data')
    config['session_path']=str(root/'data/onit/sessions')
    target.write_text(yaml.safe_dump(config,sort_keys=False))
CONFIG
model_url="https://raw.githubusercontent.com/snakers4/silero-vad/v6.2.3/src/silero_vad/data/silero_vad.onnx"
model_sha="1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
model_temp="$(mktemp)"
trap 'rm -f "$model_temp"' EXIT
curl --fail --location --silent --show-error "$model_url" --output "$model_temp"
printf '%s  %s\n' "$model_sha" "$model_temp" | sha256sum --check --status
install -m 0644 "$model_temp" models/silero_vad.onnx

if [ "$skip_spotifyd" -eq 0 ]; then
  spotify_url="https://github.com/Spotifyd/spotifyd/releases/download/v0.4.2/spotifyd-linux-aarch64-full.tar.gz"
  spotify_sha="723872217c92ce9f10692caf4e96ddd8791b373ebd6dfb2eb42152a9cb56eda2"
  spotify_temp="$(mktemp)"
  curl --fail --location --silent --show-error "$spotify_url" --output "$spotify_temp"
  printf '%s  %s\n' "$spotify_sha" "$spotify_temp" | sha256sum --check --status
  mkdir -p build/spotify-build/install/bin
  tar -xzf "$spotify_temp" -C build/spotify-build/install/bin spotifyd
  chmod 0755 build/spotify-build/install/bin/spotifyd
  rm -f "$spotify_temp"
fi

if [ "$non_interactive" -eq 1 ]; then
  bash scripts/configure.sh --non-interactive
else
  bash scripts/configure.sh
fi

chmod +x install.sh scripts/*.sh scripts/*.py
if ! bash scripts/doctor.sh; then
  echo "Installation completed. Add missing credentials or audio devices with: bash scripts/configure.sh"
fi
echo
echo "Installed. Start the complete voice stack with:"
echo "  cd $project_root && ./run_me4_voice.sh"
