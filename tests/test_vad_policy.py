import unittest
from app.audio.vad_policy import OnsetPolicy

class OnsetPolicyTests(unittest.TestCase):
    def test_playback_rejects_short_bursts_and_requires_stronger_score(self):
        p = OnsetPolicy(playback_threshold=0.85, playback_windows=7)
        self.assertFalse(any(p.update(0.8, True) for _ in range(10)))
        self.assertFalse(any(p.update(0.9, True) for _ in range(6)))
        self.assertTrue(p.update(0.9, True))

    def test_idle_sensitivity_and_transition_reset(self):
        p = OnsetPolicy(playback_threshold=0.85, playback_windows=7)
        for _ in range(6): self.assertFalse(p.update(0.9, True))
        self.assertFalse(p.update(0.9, False))
        self.assertFalse(p.update(0.9, False))
        self.assertTrue(p.update(0.9, False))

    def test_silence_and_reset_clear_evidence(self):
        p = OnsetPolicy()
        self.assertFalse(p.update(0.9, False))
        self.assertFalse(p.update(0.1, False))
        self.assertFalse(p.update(0.9, False))
        p.reset()
        self.assertFalse(p.update(0.9, False))
        self.assertFalse(p.update(0.9, False))
        self.assertTrue(p.update(0.9, False))
