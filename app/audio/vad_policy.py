"""Configurable consecutive-window onset policy for VAD experiments."""

class OnsetPolicy:
    def __init__(self, idle_threshold=0.5, idle_windows=3,
                 playback_threshold=0.85, playback_windows=7):
        if not 0 <= idle_threshold <= 1 or not 0 <= playback_threshold <= 1:
            raise ValueError("thresholds must be between 0 and 1")
        if idle_windows < 1 or playback_windows < 1:
            raise ValueError("window counts must be positive")
        self.idle_threshold, self.idle_windows = idle_threshold, idle_windows
        self.playback_threshold, self.playback_windows = playback_threshold, playback_windows
        self.reset()

    def reset(self):
        self._above = 0
        self._playback = None

    def update(self, score, playback_active):
        if self._playback != playback_active:
            self._above = 0
            self._playback = playback_active
        threshold = self.playback_threshold if playback_active else self.idle_threshold
        required = self.playback_windows if playback_active else self.idle_windows
        self._above = self._above + 1 if score >= threshold else 0
        if self._above >= required:
            self._above = 0
            return True
        return False
