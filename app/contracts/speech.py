"""Minimal asynchronous streaming speech adapter interfaces."""
from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable
from app.contracts.audio import AudioFrame

@runtime_checkable
class ASRStream(Protocol):
    async def send_audio(self, frame: AudioFrame) -> None: ...
    async def finish(self) -> str:
        """End the stream and return the final transcript."""
        ...
    async def cancel(self) -> None: ...

@runtime_checkable
class SpeechSynthesizer(Protocol):
    def synthesize(self, text: str) -> AsyncIterator[bytes]:
        """Yield PCM chunks; the implementation documents their audio format."""
        ...
    async def cancel(self) -> None: ...
