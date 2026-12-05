"""Bounded, generation-aware audio queue; no hardware playback yet."""
from collections import deque
from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class AudioChunk:
    generation_id: int
    data: bytes


class PlaybackQueue:
    def __init__(self, max_chunks: int = 64):
        if max_chunks < 1:
            raise ValueError("max_chunks must be positive")
        self._lock = Lock()
        self._max_chunks = max_chunks
        self._next_generation = 1
        self._active = None
        self._chunks = deque()
        self.rejected_stale = 0

    def start(self) -> int:
        with self._lock:
            if self._active is not None:
                raise RuntimeError("a generation is already active")
            generation = self._next_generation
            self._next_generation += 1
            self._active = generation
            return generation

    def enqueue(self, generation_id: int, data: bytes) -> bool:
        if not isinstance(data, bytes) or not data:
            raise ValueError("audio chunk must be non-empty bytes")
        with self._lock:
            if self._active is None or generation_id != self._active:
                self.rejected_stale += 1
                return False
            if len(self._chunks) >= self._max_chunks:
                raise BufferError("playback queue is full")
            self._chunks.append(AudioChunk(generation_id, data))
            return True

    def take(self) -> AudioChunk | None:
        with self._lock:
            return self._chunks.popleft() if self._chunks else None

    def cancel(self, generation_id: int) -> int:
        """Invalidate active generation and discard its queued chunks.

        Returns the number discarded. Does not flush a hardware buffer or
        retract a chunk already returned by take().
        """
        with self._lock:
            if self._active is None or generation_id != self._active:
                return 0
            count = len(self._chunks)
            self._chunks.clear()
            self._active = None
            return count

    def finish(self, generation_id: int) -> None:
        """Close a generation only after all queued chunks have been taken."""
        with self._lock:
            if self._active is None or generation_id != self._active:
                raise ValueError("generation is not active")
            if self._chunks:
                raise RuntimeError("queued audio has not been drained")
            self._active = None
