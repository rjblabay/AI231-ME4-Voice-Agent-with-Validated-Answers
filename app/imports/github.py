from __future__ import annotations

import re
from urllib.parse import urlparse

_PART = re.compile(r"[A-Za-z0-9_.-]+\Z")


def parse_repository_reference(value: str) -> tuple[str, str]:
    candidate = value.strip()
    if candidate.startswith("https://"):
        parsed = urlparse(candidate)
        if parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.query or parsed.fragment:
            raise ValueError("Use an https://github.com/OWNER/REPO reference")
        parts = [part for part in parsed.path.split("/") if part]
    else:
        parts = candidate.split("/")
    if len(parts) != 2:
        raise ValueError("Use OWNER/REPO or https://github.com/OWNER/REPO")
    owner, repository = parts
    if repository.endswith(".git"):
        repository = repository[:-4]
    if not owner or not repository or not _PART.fullmatch(owner) or not _PART.fullmatch(repository):
        raise ValueError("Repository owner and name may contain only letters, digits, dot, underscore, or hyphen")
    return owner, repository
