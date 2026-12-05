"""Confirmed profile facts, separate from examination evidence."""
import json
from pathlib import Path
import re

PROFILE = Path(__file__).resolve().parents[2] / "config" / "me4_profile.json"


def asks_for_name(transcript: str) -> bool:
    """Recognize natural questions about the speaker's own name."""
    words = re.sub(r"[^a-z ]", "", transcript.casefold()).split()
    return ("my", "name") in tuple(zip(words, words[1:])) and any(
        word in words for word in ("what", "whats", "tell", "know")
    )


def preferred_name() -> str | None:
    try:
        name = json.loads(PROFILE.read_text(encoding="utf-8")).get("preferred_name")
    except (OSError, ValueError, TypeError):
        return None
    return name.strip() if isinstance(name, str) and name.strip() else None
