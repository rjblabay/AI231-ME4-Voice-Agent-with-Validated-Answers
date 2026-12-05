"""Project-owned Ink 2 MCP endpoint."""

from fastmcp import FastMCP
from app.mcp.cartesia_tools import speech_health, transcribe_pcm16
import asyncio
import base64
import os
import secrets
from cartesia import AsyncCartesia

mcp = FastMCP("ME3 ASR MCP")
mcp.tool(speech_health, name="asr_health")
mcp.tool(transcribe_pcm16, name="transcribe_pcm16")

_sessions = {}


@mcp.tool
async def asr_stream_start() -> dict:
    """Start a bounded Ink 2 stream with local VAD-controlled finalization."""
    key = os.environ.get("CARTESIA_API_KEY", "").strip()
    if not key:
        raise ValueError("Cartesia key missing")
    stream_id = secrets.token_urlsafe(24)
    queue = asyncio.Queue(maxsize=100)

    async def run():
        transcript = []
        async with AsyncCartesia(api_key=key) as client:
            async with client.stt.manual_finalize.websocket(model="ink-2", encoding="pcm_s16le", sample_rate=16000) as ws:
                async def send():
                    while True:
                        chunk = await asyncio.wait_for(queue.get(), 35)
                        if chunk is None:
                            await ws.send("finalize")
                            await ws.send("close")
                            return
                        await ws.send_raw(chunk)

                async def receive():
                    async for event in ws:
                        if event.type == "transcript" and event.is_final:
                            transcript.append(event.text)
                        elif event.type == "error":
                            raise RuntimeError("Cartesia transcription failed")
                        elif event.type == "done":
                            return

                await asyncio.wait_for(asyncio.gather(send(), receive()), 65)
        return "".join(transcript)

    task = asyncio.create_task(run())
    _sessions[stream_id] = (queue, task)
    async def expire():
        await asyncio.sleep(90)
        entry = _sessions.pop(stream_id, None)
        if entry:
            entry[1].cancel()
            await asyncio.gather(entry[1], return_exceptions=True)
    asyncio.create_task(expire())
    return {"stream_id": stream_id}


@mcp.tool
async def asr_stream_audio(stream_id: str, audio_base64: str) -> dict:
    """Send mono 16 kHz PCM16 audio to an open stream."""
    if stream_id not in _sessions:
        raise ValueError("Unknown ASR stream")
    queue, task = _sessions[stream_id]
    if task.done():
        await task
        raise RuntimeError("ASR stream is closed")
    data = base64.b64decode(audio_base64, validate=True)
    if not data or len(data) % 2 or len(data) > 32000:
        raise ValueError("Expected up to one second of PCM16")
    queue.put_nowait(data)
    return {"status": "accepted"}


@mcp.tool
async def asr_stream_finish(stream_id: str) -> dict:
    """Finalize the current stream and return the completed transcript."""
    entry = _sessions.get(stream_id)
    if not entry:
        raise ValueError("Unknown ASR stream")
    queue, task = entry
    try:
        if not task.done():
            await queue.put(None)
        return {"transcript": await asyncio.wait_for(task, 20)}
    finally:
        _sessions.pop(stream_id, None)
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@mcp.tool
async def asr_stream_cancel(stream_id: str) -> dict:
    """Cancel the provider connection and discard the stream."""
    entry = _sessions.pop(stream_id, None)
    if entry:
        entry[1].cancel()
        await asyncio.gather(entry[1], return_exceptions=True)
    return {"status": "cancelled"}
