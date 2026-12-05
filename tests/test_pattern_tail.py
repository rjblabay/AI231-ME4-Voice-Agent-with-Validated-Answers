import unittest
from app.audio.pattern_tail import analyze_channel

class PatternTailTests(unittest.TestCase):
    def test_post_cancel_last_pulse_and_silence(self):
        frames=[(i*20_000_000,100.0 if (25<=i<50 and i%2==0) or i==57 else 1.0) for i in range(100)]
        r=analyze_channel(frames,1_000_000_000,1.0)
        self.assertTrue(r["valid"])
        self.assertEqual(r["last_active_after_cancel_ms"],140.0)

    def test_no_signal_before_cancel_is_invalid(self):
        r=analyze_channel([(i*20_000_000,1.0) for i in range(100)],1_000_000_000,1.0)
        self.assertFalse(r["valid"])

    def test_insufficient_trailing_silence_is_invalid(self):
        frames=[(i*20_000_000,100.0 if i%2==0 else 1.0) for i in range(100)]
        self.assertFalse(analyze_channel(frames,1_000_000_000,1.0)["valid"])

    def test_no_detected_post_cancel_has_upper_bound(self):
        frames=[(i*20_000_000,100.0 if 25<=i<50 and i%2==0 else 1.0) for i in range(100)]
        r=analyze_channel(frames,1_000_000_000,1.0)
        self.assertTrue(r["valid"])
        self.assertIsNone(r["last_active_after_cancel_ms"])
