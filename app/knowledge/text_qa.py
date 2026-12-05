"""Small, deterministic evidence-backed text QA baseline.

This intentionally supports only supplied UTF-8 text. It is the first ME4
vertical slice; format-specific ingestion and model-backed synthesis build on
this evidence contract later.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
import re


_TOKEN_RE = re.compile(r"[a-z0-9]+")
_QUERY_STOP_WORDS = frozenset({"a", "an", "and", "are", "for", "how", "is", "of", "the", "to", "what", "when", "where", "which", "who"})
_NO_EVIDENCE_MESSAGE = "I could not find supporting evidence in the active collection."


@dataclass(frozen=True)
class TextEvidence:
    """An exact source line with a stable, human-readable locator."""

    relative_path: str
    line_start: int
    text: str

    @property
    def citation(self) -> str:
        return f"{self.relative_path}:{self.line_start}"


@dataclass(frozen=True)
class TextAnswer:
    """A deterministic answer whose sole factual content is its evidence."""

    answer_text: str
    evidence: tuple[TextEvidence, ...]
    citations: tuple[str, ...]
    status: str


def _tokens(value: str) -> frozenset[str]:
    return frozenset(_TOKEN_RE.findall(value.casefold()))


def _validate_relative_path(relative_path: str) -> None:
    path = PurePosixPath(relative_path)
    if not relative_path or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("Source path must be a non-empty relative path without traversal")


class TextEvidenceIndex:
    """Indexes non-empty text lines for a conservative local QA baseline."""

    def __init__(self, evidence: tuple[TextEvidence, ...]):
        self._evidence = evidence

    @classmethod
    def from_text_files(cls, files: Mapping[str, str]) -> "TextEvidenceIndex":
        evidence: list[TextEvidence] = []
        for relative_path, content in sorted(files.items()):
            _validate_relative_path(relative_path)
            for line_number, line in enumerate(content.splitlines(), start=1):
                text = line.strip()
                if text:
                    evidence.append(TextEvidence(relative_path, line_number, text))
        return cls(tuple(evidence))

    def answer(self, question: str) -> TextAnswer:
        query_tokens = _tokens(question) - _QUERY_STOP_WORDS
        best: TextEvidence | None = None
        best_score = 0
        for item in self._evidence:
            score = len(query_tokens & _tokens(item.text))
            if score > best_score:
                best = item
                best_score = score
        if best is None:
            return TextAnswer(_NO_EVIDENCE_MESSAGE, (), (), "insufficient_evidence")
        return TextAnswer(best.text, (best,), (best.citation,), "supported")
