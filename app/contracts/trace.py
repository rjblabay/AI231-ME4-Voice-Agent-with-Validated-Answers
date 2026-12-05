"""Validate a single-run JSONL event trace without application logs."""
import argparse
from datetime import datetime
import json
import sys
from app.contracts.events import SCHEMA_VERSION

_FIELDS={"schema_version","run_id","trial_id","session_id","turn_id","generation_id",
         "sequence","monotonic_ns","wall_time_utc","component","event","payload"}
# These lifecycle pairs are checked when the closing event occurs. An open
# lifecycle at EOF is allowed: capture may end while a response is in flight.
_PREDECESSORS={"speaker_last_sample":"speaker_first_sample",
               "asr_first_partial":"asr_stream_started", "asr_final":"asr_stream_started",
               "llm_first_token":"llm_request_started", "llm_completed":"llm_request_started",
               "tts_first_audio":"tts_request_started", "tts_completed":"tts_request_started",
               "overlap_ended":"overlap_started"}

def validate_trace(stream):
    errors=[]; previous_sequence=0; previous_time=None; run_id=None; seen=set(); count=0
    for line_no,line in enumerate(stream,1):
        if not line.strip():
            errors.append(f"line {line_no}: blank line"); continue
        try:
            record=json.loads(line,parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
        except (ValueError, json.JSONDecodeError) as exc:
            errors.append(f"line {line_no}: invalid JSON ({exc})"); continue
        count+=1
        if not isinstance(record,dict):
            errors.append(f"line {line_no}: event must be an object"); continue
        missing=_FIELDS-record.keys()
        if missing:
            errors.append(f"line {line_no}: missing fields: {', '.join(sorted(missing))}"); continue
        if record["schema_version"] != SCHEMA_VERSION:
            errors.append(f"line {line_no}: unsupported schema version")
        for key in ("run_id","component","event"):
            if not isinstance(record[key],str) or not record[key].strip():
                errors.append(f"line {line_no}: {key} must be a non-empty string")
        for key in ("trial_id","session_id","turn_id","generation_id"):
            val=record[key]
            if val is not None and (not isinstance(val,str) or not val.strip()):
                errors.append(f"line {line_no}: {key} must be null or a non-empty string")
        if run_id is None: run_id=record["run_id"]
        elif record["run_id"] != run_id: errors.append(f"line {line_no}: mixed run_id values")
        seq=record["sequence"]
        if type(seq) is not int or seq != previous_sequence+1:
            errors.append(f"line {line_no}: sequence must be consecutive after {previous_sequence}")
        if type(seq) is int: previous_sequence=seq
        stamp=record["monotonic_ns"]
        if type(stamp) is not int or stamp < 0:
            errors.append(f"line {line_no}: monotonic_ns must be a nonnegative integer")
        elif previous_time is not None and stamp < previous_time:
            errors.append(f"line {line_no}: monotonic timestamp decreased")
        if type(stamp) is int: previous_time=stamp
        try:
            wall=record["wall_time_utc"]
            if not isinstance(wall,str) or not wall.endswith("Z"): raise ValueError()
            datetime.fromisoformat(wall[:-1]+"+00:00")
        except ValueError:
            errors.append(f"line {line_no}: wall_time_utc must be a UTC timestamp ending in Z")
        if not isinstance(record["payload"],dict):
            errors.append(f"line {line_no}: payload must be an object")
        event=record["event"]
        if not isinstance(event,str): continue
        ids=tuple(record[k] if isinstance(record[k],str) or record[k] is None else None
                  for k in ("trial_id","session_id","turn_id","generation_id"))
        predecessor=_PREDECESSORS.get(event)
        if predecessor and (ids,predecessor) not in seen:
            errors.append(f"line {line_no}: {event} requires earlier {predecessor} with matching identifiers")
        seen.add((ids,event))
    if not count: errors.append("trace contains no events")
    return errors

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace")
    args=parser.parse_args()
    try:
        with open(args.trace,encoding="utf-8") as stream: errors=validate_trace(stream)
    except (OSError, UnicodeError) as exc:
        print(f"Cannot read trace: {exc}",file=sys.stderr); return 2
    if errors:
        for error in errors: print(error,file=sys.stderr)
        return 1
    print("Trace valid"); return 0

if __name__ == "__main__": raise SystemExit(main())
