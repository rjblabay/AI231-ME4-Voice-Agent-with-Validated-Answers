import unittest
from app.config.settings import ConfigurationError, Settings

class SettingsTests(unittest.TestCase):
    def valid(self):
        return {"AUDIO_INPUT_SOURCE":"aec_source", "AUDIO_OUTPUT_SINK":"aec_sink",
                "ASR_PROVIDER":"asr-demo", "LLM_PROVIDER":"llm-demo",
                "TTS_PROVIDER":"piper", "AUDIO_SAMPLE_RATE":"16000"}

    def test_missing_required_values_report_names_without_secrets(self):
        with self.assertRaises(ConfigurationError) as cm:
            Settings.from_mapping({"ASR_API_KEY":"sensitive-secret"})
        self.assertIn("AUDIO_INPUT_SOURCE", str(cm.exception))
        self.assertNotIn("sensitive-secret", str(cm.exception))

    def test_valid_settings_and_secret_hidden_from_repr(self):
        values = self.valid(); values["ASR_API_KEY"] = "sensitive-secret"
        settings = Settings.from_mapping(values)
        self.assertEqual(settings.audio_sample_rate, 16000)
        self.assertEqual(settings.audio_input_source, "aec_source")
        self.assertEqual(settings.asr_api_key, "sensitive-secret")
        self.assertNotIn("sensitive-secret", repr(settings))

    def test_invalid_rate_rejected(self):
        for rate in ("abc", "0", "-1"):
            with self.subTest(rate=rate), self.assertRaises(ConfigurationError):
                Settings.from_mapping(self.valid() | {"AUDIO_SAMPLE_RATE":rate})

    def test_whitespace_is_not_a_provider(self):
        with self.assertRaises(ConfigurationError):
            Settings.from_mapping(self.valid() | {"ASR_PROVIDER":"   "})
