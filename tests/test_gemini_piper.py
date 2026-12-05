import unittest
from unittest.mock import patch

from app.gemini_piper import speak


class PiperPlaybackTest(unittest.TestCase):
    @patch("app.gemini_piper.subprocess.run")
    def test_synthesizes_text_before_playback(self, run):
        speak("Hello there.", "python-piper", "voice.onnx", "speaker-node")
        self.assertEqual(len(run.call_args_list), 2)
        synth, play = run.call_args_list
        self.assertEqual(synth.kwargs["input"], "Hello there.")
        self.assertTrue(synth.kwargs["check"])
        self.assertEqual(play.args[0][:3], ["pw-play", "--target", "speaker-node"])
        self.assertTrue(play.kwargs["check"])
        self.assertEqual(synth.args[0][-1], play.args[0][-1])

    @patch("app.gemini_piper.subprocess.run")
    def test_does_not_play_if_piper_fails(self, run):
        run.side_effect = RuntimeError("Piper failed")
        with self.assertRaises(RuntimeError):
            speak("Hello", "python-piper", "voice.onnx", None)
        self.assertEqual(run.call_count, 1)
