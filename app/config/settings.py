"""Configuration boundary. Read from an explicit mapping or the environment."""
from dataclasses import dataclass, field
from collections.abc import Mapping
import os

class ConfigurationError(ValueError):
    """Missing or invalid settings; never includes secret values."""

@dataclass(frozen=True)
class Settings:
    audio_input_source: str
    audio_output_sink: str
    asr_provider: str
    llm_provider: str
    tts_provider: str
    audio_sample_rate: int = 16000
    asr_api_key: str | None = field(default=None, repr=False)
    llm_api_key: str | None = field(default=None, repr=False)
    tts_api_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_mapping(cls, values: Mapping[str, str]) -> "Settings":
        names = ("AUDIO_INPUT_SOURCE", "AUDIO_OUTPUT_SINK",
                 "ASR_PROVIDER", "LLM_PROVIDER", "TTS_PROVIDER")
        missing = [name for name in names if not values.get(name, "").strip()]
        if missing:
            raise ConfigurationError("Missing required settings: " + ", ".join(missing))
        try:
            rate = int(values.get("AUDIO_SAMPLE_RATE", "16000"))
        except ValueError as exc:
            raise ConfigurationError("AUDIO_SAMPLE_RATE must be a positive integer") from exc
        if rate <= 0:
            raise ConfigurationError("AUDIO_SAMPLE_RATE must be a positive integer")
        return cls(
            audio_input_source=values["AUDIO_INPUT_SOURCE"].strip(),
            audio_output_sink=values["AUDIO_OUTPUT_SINK"].strip(),
            asr_provider=values["ASR_PROVIDER"].strip(),
            llm_provider=values["LLM_PROVIDER"].strip(),
            tts_provider=values["TTS_PROVIDER"].strip(),
            audio_sample_rate=rate,
            asr_api_key=values.get("ASR_API_KEY") or None,
            llm_api_key=values.get("LLM_API_KEY") or None,
            tts_api_key=values.get("TTS_API_KEY") or None,
        )

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls.from_mapping(os.environ)
