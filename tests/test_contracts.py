import asyncio
import unittest
from app.contracts.audio import AudioFrame, AudioFormat, Capture, Playback
from app.contracts.speech import ASRStream, SpeechSynthesizer

class FakeCapture:
    async def read(self):
        return AudioFrame(data=b"\x00\x00", monotonic_ns=1)
    async def close(self): pass

class FakePlayback:
    async def write(self, generation_id, data): pass
    async def cancel(self, generation_id): pass
    async def close(self): pass

class FakeASR:
    async def send_audio(self, frame): pass
    async def finish(self): return "hello"
    async def cancel(self): pass

class FakeTTS:
    async def synthesize(self, text):
        yield b"pcm"
    async def cancel(self): pass

class ContractTests(unittest.TestCase):
    def test_audio_format_and_adapters(self):
        fmt=AudioFormat(sample_rate=16000, channels=1, sample_width_bytes=2)
        self.assertEqual(fmt.sample_rate,16000)
        self.assertIsInstance(FakeCapture(),Capture)
        self.assertIsInstance(FakePlayback(),Playback)
        self.assertEqual(asyncio.run(FakeCapture().read()).data,b"\x00\x00")

    def test_speech_adapters(self):
        self.assertIsInstance(FakeASR(),ASRStream)
        self.assertIsInstance(FakeTTS(),SpeechSynthesizer)
        self.assertEqual(asyncio.run(FakeASR().finish()),"hello")
