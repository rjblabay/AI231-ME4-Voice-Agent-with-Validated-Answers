import asyncio
import io
import unittest
import wave
from unittest.mock import AsyncMock, patch

from app.voice_turn import record_wav, run_turn


class VoiceTurnTests(unittest.IsolatedAsyncioTestCase):
    async def test_record_closes_device_and_produces_mono_wav(self):
        class Frame:
            data = b"\x01\x00" * 320
        device = AsyncMock()
        device.read.return_value = Frame()
        audio = await record_wav(device, 1)
        device.close.assert_awaited_once()
        with wave.open(io.BytesIO(audio), "rb") as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2))
            self.assertEqual(wav.getnframes(), 16000)

    async def test_record_closes_device_on_capture_failure(self):
        device = AsyncMock()
        device.read.side_effect = RuntimeError("capture failed")
        with self.assertRaisesRegex(RuntimeError, "capture failed"):
            await record_wav(device, 1)
        device.close.assert_awaited_once()

    async def test_empty_transcript_is_not_sent_to_llm(self):
        with patch("app.voice_turn.transcribe", new=AsyncMock(return_value="")), \
             patch("app.voice_turn.ask_gemini", new=AsyncMock()) as ask, \
             patch("app.voice_turn.speak") as speak:
            with self.assertRaisesRegex(RuntimeError, "No speech"):
                await run_turn(b"audio", "key", "model", "python", "voice", None)
            ask.assert_not_awaited()
            speak.assert_not_called()
