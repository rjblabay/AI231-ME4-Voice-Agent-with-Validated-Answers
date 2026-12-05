#!/usr/bin/env python3
"""Check the local installation without printing credential values."""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import shlex
import socket
import stat
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent
MODEL_SHA256 = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
SERVICES = {"task": 8766, "asr": 8767, "tts": 8768, "spotify": 8770, "telegram": 8771, "dashboard": 8780}


def load_environment(path: Path) -> dict[str, str]:
    values = {}
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            if not raw.strip() or raw.lstrip().startswith("#") or "=" not in raw:
                continue
            key, value = raw.split("=", 1)
            parsed = shlex.split(value)
            values[key] = parsed[0] if len(parsed) == 1 else ""
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--services", action="store_true", help="also require all loopback services")
    args = parser.parse_args()
    failures = []
    config_base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    config = config_base / "full-duplex-agent" / "onit_voice_agent.env"
    values = load_environment(config)
    if not config.is_file():
        failures.append("protected configuration is missing")
    elif stat.S_IMODE(config.stat().st_mode) != 0o600:
        failures.append("protected configuration mode must be 600")
    for key in ("OLLAMA_API_KEY", "CARTESIA_API_KEY", "AUDIO_INPUT_SOURCE", "AUDIO_OUTPUT_SINK"):
        if not values.get(key):
            failures.append(f"{key} is not configured")
    model = ROOT / "models" / "silero_vad.onnx"
    if not model.is_file() or hashlib.sha256(model.read_bytes()).hexdigest() != MODEL_SHA256:
        failures.append("Silero model is missing or has the wrong checksum")
    for module in ("cartesia", "fastmcp", "huggingface_hub", "onnxruntime", "onit", "uvicorn"):
        try:
            importlib.import_module(module)
        except Exception:
            failures.append(f"Python module {module} is unavailable")
    for command in ("pw-cli", "pw-dump", "pw-play", "pw-record"):
        if subprocess.call(("sh", "-c", f"command -v {command} >/dev/null")):
            failures.append(f"system command {command} is unavailable")
    if args.services:
        for name, port in SERVICES.items():
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    pass
            except OSError:
                failures.append(f"{name} service is not listening on {port}")
    if failures:
        print("Doctor found problems:")
        for failure in failures:
            print(" -", failure)
        return 1
    print("ME3 installation checks passed" + ("; all services are listening" if args.services else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
