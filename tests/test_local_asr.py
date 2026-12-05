import io
import json
import unittest
import wave

from app.local_asr import recognize_wav


def wav_bytes(channels=1, rate=16000, width=2):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(b"\0" * width * channels * rate)
    return output.getvalue()


class Recognizer:
    def __init__(self):
        self.calls = 0

    def AcceptWaveform(self, chunk):
        self.calls += 1
        return self.calls == 1

    def Result(self):
        return json.dumps({"text": "hello"})

    def FinalResult(self):
        return json.dumps({"text": "world"})


class LocalASRTest(unittest.TestCase):
    def test_collects_completed_and_final_segments(self):
        self.assertEqual(recognize_wav(wav_bytes(), Recognizer()), "hello world")

    def test_rejects_wrong_audio_format(self):
        with self.assertRaisesRegex(ValueError, "16 kHz mono"):
            recognize_wav(wav_bytes(channels=2), Recognizer())
