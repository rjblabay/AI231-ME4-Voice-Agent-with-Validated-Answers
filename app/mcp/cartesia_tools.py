"""Cartesia speech operations exposed by project-owned MCP servers."""

import base64
import os
import time


def _client():
    from cartesia import Cartesia

    key = os.environ.get("CARTESIA_API_KEY", "").strip()
    if not key:
        raise RuntimeError("CARTESIA_API_KEY is not configured on the Pi")
    return Cartesia(api_key=key)


def speech_health() -> dict[str, str]:
    return {"provider": "cartesia", "status": "configured" if os.environ.get("CARTESIA_API_KEY", "").strip() else "missing_key"}


def transcribe_pcm16(audio_base64: str) -> dict[str, str]:
    """Transcribe one VAD-delimited, mono 16 kHz PCM utterance using Ink 2."""
    pcm = base64.b64decode(audio_base64, validate=True)
    if not pcm or len(pcm) % 2 or len(pcm) > 16000 * 2 * 30:
        raise ValueError("Expected 1–30 seconds of mono 16 kHz PCM16 audio")
    transcript = ""
    with _client().stt.manual_finalize.websocket(
        model="ink-2", encoding="pcm_s16le", sample_rate=16000
    ) as connection:
        for offset in range(0, len(pcm), 3200):
            connection.send_raw(pcm[offset:offset + 3200])
            time.sleep(min((len(pcm) - offset) / 32000, 0.1))
        connection.send("finalize")
        connection.send("close")
        for event in connection:
            if event.type == "transcript" and event.is_final:
                transcript += event.text
            elif event.type == "error":
                raise RuntimeError("Cartesia STT failed")
            elif event.type == "done":
                break
    return {"model": "ink-2", "transcript": transcript}


def synthesize_pcm16(text: str, voice_id: str) -> dict[str, object]:
    """Synthesize one short reply as raw mono 16 kHz PCM16 using Sonic."""
    if not text.strip() or len(text) > 1000:
        raise ValueError("Expected 1–1000 characters of text")
    if not voice_id.strip():
        raise ValueError("voice_id is required")
    audio = _client().tts.generate(
        model_id="sonic-3.6", transcript=text, voice=voice_id,
        output_format={"container": "raw", "encoding": "pcm_s16le", "sample_rate": 16000},
        language="en",
    ).read()
    return {"model": "sonic-3.6", "sample_rate": 16000, "encoding": "pcm_s16le", "audio_base64": base64.b64encode(audio).decode("ascii")}
