"""Audio interfaces; implementations must document backpressure and cancellation."""
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

@dataclass(frozen=True)
class AudioFormat:
    sample_rate: int
    channels: int
    sample_width_bytes: int

@dataclass(frozen=True)
class AudioFrame:
    data: bytes
    monotonic_ns: int

@runtime_checkable
class Capture(Protocol):
    async def read(self) -> AudioFrame:
        """Read one frame with a monotonic capture timestamp."""
        ...
    async def close(self) -> None: ...

@runtime_checkable
class Playback(Protocol):
    async def write(self, generation_id: int, data: bytes) -> None:
        """Submit PCM for an active generation, applying bounded backpressure."""
        ...
    async def cancel(self, generation_id: int) -> None:
        """Cancel a generation; actual audible flush semantics are adapter-specific."""
        ...
    async def close(self) -> None: ...
