"""Version 1 event registry and a thread-safe, single-process JSONL recorder."""
from datetime import datetime, timezone
import json
import threading
import time

SCHEMA_VERSION = "1.0"
EVENT_REGISTRY = frozenset({
    "mic_stream_opened", "mic_first_frame", "fixture_speech_start", "fixture_speech_end",
    "vad_speech_start", "vad_speech_end", "end_of_turn_committed",
    "asr_stream_started", "asr_first_partial", "asr_final", "asr_cancelled",
    "llm_request_started", "llm_first_token", "llm_completed", "llm_cancelled",
    "tts_request_started", "tts_first_audio", "tts_completed", "tts_cancelled",
    "speaker_first_sample", "speaker_last_sample", "playback_flushed", "underrun",
    "overlap_started", "overlap_ended", "overlap_decision", "cancel_requested",
    "tool_call_started", "tool_confirmation_requested", "tool_result_received",
    "state_transition", "service_health", "resource_sample", "error",
})

class EventRecorder:
    """One instance owns one stream. Thread-safe, but not multi-process safe.

    Identifiers supplied at creation are defaults; per-event identifiers override
    them. The caller owns and closes the stream. Do not share a stream between
    recorder instances. Never pass secrets or raw audio in payload.
    """
    def __init__(self, stream, *, run_id, trial_id=None, session_id=None,
                 turn_id=None, generation_id=None):
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        defaults = dict(trial_id=trial_id, session_id=session_id,
                        turn_id=turn_id, generation_id=generation_id)
        if any(v is not None and (not isinstance(v,str) or not v.strip()) for v in defaults.values()):
            raise ValueError("identifiers must be non-empty strings or None")
        self._stream=stream
        self._run_id=run_id
        self._defaults=defaults
        self._lock=threading.Lock()
        self._sequence=0

    def emit(self, *, component, event, payload=None, **identifiers):
        if any(not isinstance(v,str) or not v.strip() for v in (component,event)):
            raise ValueError("component and event must be non-empty strings")
        if payload is None: payload = {}
        if not isinstance(payload,dict): raise ValueError("payload must be an object")
        if set(identifiers) - self._defaults.keys():
            raise ValueError("unknown identifier")
        ids=self._defaults | identifiers
        if any(v is not None and (not isinstance(v,str) or not v.strip()) for v in ids.values()):
            raise ValueError("identifiers must be non-empty strings or None")
        # Validate payload before consuming sequence numbers; reject NaN/Infinity.
        json.dumps(payload, allow_nan=False)
        with self._lock:
            record={"schema_version":SCHEMA_VERSION,"run_id":self._run_id,**ids,
                    "sequence":self._sequence+1,"monotonic_ns":time.monotonic_ns(),
                    "wall_time_utc":datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),
                    "component":component,"event":event,"payload":payload}
            encoded=json.dumps(record,allow_nan=False,separators=(",",":"))
            self._stream.write(encoded+"\n")
            self._stream.flush()
            self._sequence+=1
            return record
