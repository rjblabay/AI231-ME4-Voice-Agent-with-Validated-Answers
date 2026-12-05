"""Project-owned Sonic MCP endpoint."""

from fastmcp import FastMCP
from app.mcp.cartesia_tools import speech_health, synthesize_pcm16
import asyncio
import base64
import os
import secrets
from cartesia import AsyncCartesia

mcp = FastMCP("ME3 TTS MCP")
mcp.tool(speech_health, name="tts_health")
mcp.tool(synthesize_pcm16, name="synthesize_pcm16")

_streams = {}


@mcp.tool
async def tts_stream_start(text: str, voice_id: str) -> dict:
    """Start streaming one short text segment; poll chunks using the returned ID."""
    if not text.strip() or len(text) > 1000 or not voice_id.strip():
        raise ValueError("A voice ID and 1–1000 characters are required")
    key = os.environ.get("CARTESIA_API_KEY", "").strip()
    if not key:
        raise ValueError("Cartesia key missing")
    stream_id = secrets.token_urlsafe(24)
    queue = asyncio.Queue(maxsize=16)

    async def produce():
        try:
            # The full segment is already available. Stream HTTP bytes directly;
            # no continuation context or separate WebSocket finalization is needed.
            async with AsyncCartesia(api_key=key,timeout=20,max_retries=0) as client:
                async with client.tts.with_streaming_response.generate(
                    model_id="sonic-3.6", transcript=text, voice=voice_id,
                    output_format={"container":"raw","encoding":"pcm_s16le","sample_rate":16000},
                    language="en") as response:
                    async for audio in response.iter_bytes(chunk_size=3200):
                        if audio:
                            await queue.put({"status":"audio","audio_base64":base64.b64encode(audio).decode("ascii")})
            await queue.put({"status": "done"})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await queue.put({"status":"error","error_type":type(exc).__name__})

    task = asyncio.create_task(produce())
    _streams[stream_id] = (queue, task)
    async def expire():
        await asyncio.sleep(90)
        entry = _streams.pop(stream_id, None)
        if entry:
            entry[1].cancel()
            await asyncio.gather(entry[1], return_exceptions=True)
    asyncio.create_task(expire())
    return {"stream_id": stream_id}


@mcp.tool
async def tts_stream_next(stream_id: str) -> dict:
    """Get the next audio chunk from a streaming synthesis."""
    if stream_id not in _streams:
        raise ValueError("Unknown stream")
    queue, task = _streams[stream_id]
    result = await asyncio.wait_for(queue.get(), timeout=30)
    if result["status"] in ("done", "error"):
        _streams.pop(stream_id, None)
    return result


@mcp.tool
async def tts_stream_cancel(stream_id: str) -> dict:
    """Cancel a synthesis and close its provider connection."""
    entry = _streams.pop(stream_id, None)
    if entry:
        entry[1].cancel()
        await asyncio.gather(entry[1], return_exceptions=True)
    return {"status": "cancelled"}
