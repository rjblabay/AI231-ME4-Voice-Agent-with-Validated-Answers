import unittest
from app.audio.cancellation_measure import estimate_tail, tone_established

class CancellationMeasureTests(unittest.TestCase):
    def test_tail_and_return_to_silence(self):
        frames=[(i*20_000_000,100.0 if 25<=i<=54 else 1.0) for i in range(80)]
        r=estimate_tail(frames,cancel_ns=1_000_000_000,baseline=1.0)
        self.assertTrue(r["valid"])
        self.assertAlmostEqual(r["tail_ms"],80.0)

    def test_quiet_or_continued_tone_is_invalid(self):
        self.assertFalse(estimate_tail([(i*20_000_000,1.0) for i in range(100)],1_000_000_000,1.0)["valid"])
        self.assertFalse(estimate_tail([(i*20_000_000,100.0) for i in range(100)],1_000_000_000,1.0)["valid"])

    def test_late_reappearance_is_included(self):
        frames=[(i*20_000_000,100.0 if 25<=i<=52 or i==65 else 1.0) for i in range(100)]
        r=estimate_tail(frames,1_000_000_000,1.0)
        self.assertTrue(r["valid"])
        self.assertEqual(r["tail_ms"],300.0)

class ToneReadinessTests(unittest.TestCase):
    def test_requires_sustained_tone_above_background(self):
        frames=[(i*20_000_000,100.0) for i in range(30)]
        self.assertTrue(tone_established(frames, 580_000_000, baseline=2))
        self.assertFalse(tone_established(frames[:4], 580_000_000, baseline=2))
        mixed=[(i*20_000_000,100.0 if i<5 else 2.0) for i in range(30)]
        self.assertFalse(tone_established(mixed, 580_000_000, baseline=2))
        self.assertFalse(tone_established(frames, 580_000_000, baseline=40))
