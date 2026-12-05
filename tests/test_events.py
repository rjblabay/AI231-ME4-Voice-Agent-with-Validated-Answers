import io
import json
import threading
import unittest
from app.contracts.events import EventRecorder
from app.contracts.trace import validate_trace

class EventTests(unittest.TestCase):
    def test_concurrent_writes_are_complete_and_ordered(self):
        output=io.StringIO()
        recorder=EventRecorder(output, run_id="run")
        def emit():
            for _ in range(50): recorder.emit(component="test", event="service_health")
        threads=[threading.Thread(target=emit) for _ in range(4)]
        for t in threads: t.start()
        for t in threads: t.join()
        records=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r["sequence"] for r in records],list(range(1,201)))
        self.assertEqual(validate_trace(io.StringIO(output.getvalue())), [])

    def test_interruption_trace_is_valid(self):
        out=io.StringIO(); r=EventRecorder(out,run_id="r",session_id="s",turn_id="t",generation_id="g")
        for event in ("speaker_first_sample","cancel_requested","speaker_last_sample","playback_flushed"):
            r.emit(component="playback",event=event)
        self.assertEqual(validate_trace(io.StringIO(out.getvalue())),[])

    def test_truncation_missing_fields_duplicate_and_time_reversal(self):
        out=io.StringIO(); r=EventRecorder(out,run_id="r")
        r.emit(component="test",event="service_health")
        first=json.loads(out.getvalue())
        duplicate=first | {"monotonic_ns": first["monotonic_ns"]-1}
        records=[first, duplicate, {"schema_version":"1.0"}]
        text="".join(json.dumps(x)+"\n" for x in records)+'{"broken":'
        errors=validate_trace(io.StringIO(text))
        self.assertTrue(any("sequence" in e for e in errors),errors)
        self.assertTrue(any("monotonic" in e for e in errors),errors)
        self.assertTrue(any("missing" in e for e in errors),errors)
        self.assertTrue(any("JSON" in e for e in errors),errors)

    def test_impossible_order_within_generation(self):
        out=io.StringIO(); r=EventRecorder(out,run_id="r",generation_id="g")
        r.emit(component="playback",event="speaker_last_sample")
        self.assertTrue(any("speaker_first_sample" in e for e in validate_trace(io.StringIO(out.getvalue()))))

    def test_invalid_event_does_not_consume_sequence(self):
        out=io.StringIO(); r=EventRecorder(out,run_id="r")
        with self.assertRaises(ValueError):
            r.emit(component="",event="service_health")
        r.emit(component="test",event="service_health")
        self.assertEqual(json.loads(out.getvalue())["sequence"],1)
