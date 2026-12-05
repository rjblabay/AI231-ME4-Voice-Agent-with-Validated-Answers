#!/usr/bin/env python3
"""Write the agent's protected environment file without displaying secrets."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


FIELDS = (
    ("OLLAMA_API_KEY", "Ollama API key", True),
    ("CARTESIA_API_KEY", "Cartesia API key", True),
    ("OPENWEATHERMAP_API_KEY", "OpenWeatherMap API key", False),
    ("GITHUB_TOKEN", "GitHub token", False),
    ("HF_TOKEN", "Hugging Face token", False),
    ("SPOTIFY_CLIENT_ID", "Spotify client ID", False),
    ("TELEGRAM_BOT_TOKEN", "Telegram bot token", False),
    ("TELEGRAM_ALLOWED_CHAT_IDS", "Allowed Telegram chat ID", False),
)


def config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "full-duplex-agent" / "onit_voice_agent.env"


def read_existing(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        try:
            parsed = shlex.split(value, posix=True)
        except ValueError:
            continue
        values[key] = parsed[0] if len(parsed) == 1 else ""
    return values


def audio_nodes() -> tuple[list[dict], list[dict]]:
    try:
        output = subprocess.check_output(("pw-dump",), text=True, stderr=subprocess.DEVNULL)
        objects = json.loads(output)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        return [], []
    nodes = []
    for item in objects:
        props = item.get("info", {}).get("props", {})
        name = props.get("node.name")
        media_class = props.get("media.class")
        if name and media_class in {"Audio/Source", "Audio/Sink"}:
            nodes.append({"name": name, "description": props.get("node.description", name), "class": media_class})
    return ([node for node in nodes if node["class"] == "Audio/Source"],
            [node for node in nodes if node["class"] == "Audio/Sink"])


def choose(label: str, nodes: list[dict], current: str) -> str:
    if not nodes:
        return current
    print(f"\n{label} devices")
    for number, node in enumerate(nodes, 1):
        selected = " (current)" if node["name"] == current else ""
        print(f"  {number}. {node['description']} [{node['name']}]{selected}")
    answer = input(f"Choose 1-{len(nodes)} or press Enter to keep the current value: ").strip()
    if not answer:
        return current or nodes[0]["name"]
    if answer.isdigit() and 1 <= int(answer) <= len(nodes):
        return nodes[int(answer) - 1]["name"]
    print("Invalid selection; keeping the current value.")
    return current


def write_config(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lines = [
        "# Generated locally by scripts/configure.py. Never commit this file.",
        "# Re-run bash scripts/configure.sh to update it.",
    ]
    order = [field[0] for field in FIELDS] + ["SPOTIFY_REDIRECT_URI", "AUDIO_INPUT_SOURCE", "AUDIO_OUTPUT_SINK"]
    lines.extend(f"{key}={shlex.quote(values.get(key, ''))}" for key in order)
    descriptor, temporary = tempfile.mkstemp(prefix=".onit_voice_agent.", dir=path.parent, text=True)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--non-interactive", action="store_true")
    args = parser.parse_args()
    path = config_path()
    values = read_existing(path)
    interactive = not args.non_interactive and sys.stdin.isatty()
    if interactive:
        print("Credentials are saved only in", path)
        for key, label, required in FIELDS:
            status = "configured" if values.get(key) else ("required" if required else "optional")
            answer = getpass.getpass(f"{label} [{status}; Enter keeps current]: ").strip()
            if answer:
                values[key] = answer
        values.setdefault("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8769/callback")
        sources, sinks = audio_nodes()
        values["AUDIO_INPUT_SOURCE"] = choose("Microphone", sources, values.get("AUDIO_INPUT_SOURCE", ""))
        values["AUDIO_OUTPUT_SINK"] = choose("Speaker", sinks, values.get("AUDIO_OUTPUT_SINK", ""))
    else:
        values.setdefault("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8769/callback")
    write_config(path, values)
    missing = [key for key, _, required in FIELDS if required and not values.get(key)]
    print("Saved protected configuration:", path)
    if missing:
        print("Still required:", ", ".join(missing))


if __name__ == "__main__":
    main()
