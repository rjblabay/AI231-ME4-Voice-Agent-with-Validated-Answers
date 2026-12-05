"""Guided, exploratory Piper/AEC/Silero interruption benchmark.

The speech windows are prompted, not manually annotated speech boundaries.
No audio is stored. Event timestamps reflect delivery to this process.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid

import numpy as np
import onnxruntime as ort
from audio.vad_policy import OnsetPolicy

ROOT = Path(__file__).resolve().parent.parent
MIC = "alsa_input.usb-mvsilcon_MU5000_usb_audio_20250226-00.mono-fallback"
SINK = "bluez_output.81_AF_29_0A_73_83.1"
ARGS = (f'{{ capture.props = {{ target.object = "{MIC}" }} playback.props = {{ target.object = "{SINK}" }} '
        'source.props = { node.name = "duplex_benchmark_source" } sink.props = { node.name = "duplex_benchmark_sink" } }')
QUIET_END = 8.0
WINDOWS = [(8.0, 11.0, "Stop, please."), (13.0, 16.0, "What time is it?")]
END_TIME = 17.0


def evaluate(events, start, windows=WINDOWS, quiet_end=QUIET_END):
    relative = [{"type": kind, "seconds": round(t - start, 3)} for kind, t in events]
    quiet_starts = sum(e["type"] == "start" and 0 <= e["seconds"] < quiet_end for e in relative)
    results = []
    for begin, end, prompt in windows:
        # An event that starts just before a cue and is still active at the cue
        # counts as overlapping, but does not get a cue-to-start value.
        active = False
        first = None
        for e in relative:
            if e["seconds"] < begin:
                active = e["type"] == "start"
            elif e["seconds"] < end and e["type"] == "start" and first is None:
                first = e["seconds"]
        results.append({"prompt": prompt, "window_seconds": [begin, end],
                        "event_overlaps_window": active or first is not None,
                        "new_start_in_window": first is not None,
                        "cue_to_event_seconds": round(first - begin, 3) if first is not None else None,
                        "already_active_at_cue": active})
    return relative, quiet_starts, results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=1, choices=range(1, 11))
    parser.add_argument("--reference-delay-ms", type=int, default=0, choices=range(0, 501, 50), help="Experimental AEC playback reference delay (0-500 ms)")
    parser.add_argument("--fixture", type=Path, default=ROOT / "fixtures/piper-agent-speech.wav", help="Audio file for playback through the AEC sink")
    parser.add_argument("--playback-aware", action="store_true", help="Enable experimental playback-specific VAD onset policy")
    parser.add_argument("--playback-threshold", type=float, default=0.85)
    parser.add_argument("--playback-windows", type=int, default=7, help="Consecutive 32 ms windows required during playback")
    parser.add_argument("--playback-tail-ms", type=int, default=500, help="Estimated audible output tail after player exits")
    args = parser.parse_args()
    if not args.fixture.is_file():
        parser.error(f"audio file not found: {args.fixture}")
    if not 0 <= args.playback_threshold <= 1 or args.playback_windows < 1 or args.playback_tail_ms < 0:
        parser.error("threshold must be 0-1, windows positive, and tail nonnegative")
    module_args = ARGS[:-1] + f" buffer.max_size = 1000 buffer.play_delay = {args.reference_delay_ms}/1000 }}"
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    model = ort.InferenceSession(str(ROOT / "models/silero_vad.onnx"), sess_options=options, providers=["CPUExecutionProvider"])
    module = subprocess.Popen(["pw-cli"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    recorder = player = None
    try:
        module.stdin.write("load-module libpipewire-module-echo-cancel " + module_args + "\n")
        module.stdin.flush(); time.sleep(3)
        status = subprocess.run(["wpctl", "status"], capture_output=True, text=True, check=True).stdout
        if "duplex_benchmark_source" not in status or "duplex_benchmark_sink" not in status:
            raise RuntimeError("Echo-cancellation devices not available")
        results = []
        for trial in range(1, args.trials + 1):
            input(f"\nTrial {trial}/{args.trials}: press Enter when ready. Stay quiet until prompted. ")
            recorder = subprocess.Popen(["pw-record", "--target", "duplex_benchmark_source", "--rate", "16000", "--channels", "1", "--format", "s16", "--raw", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            events, errors = [], []
            stop = threading.Event()
            playback_active = threading.Event()
            def detect():
                try:
                    state = np.zeros((2, 1, 128), np.float32)
                    context = np.zeros((1, 64), np.float32)
                    pending = bytearray(); speaking = False; below = 0
                    onset = OnsetPolicy(playback_threshold=args.playback_threshold,
                                        playback_windows=args.playback_windows)
                    while not stop.is_set():
                        block = recorder.stdout.read(640)
                        if len(block) != 640: break
                        pending.extend(block)
                        while len(pending) >= 1024:
                            chunk = np.frombuffer(bytes(pending[:1024]), dtype="<i2").astype(np.float32).reshape(1, 512) / 32768
                            del pending[:1024]
                            x = np.concatenate((context, chunk), axis=1)
                            probability, state = model.run(None, {"input": x, "state": state, "sr": np.array(16000, dtype=np.int64)})
                            context = x[:, -64:].copy(); score = float(probability.item())
                            if not speaking:
                                active = args.playback_aware and playback_active.is_set()
                                if onset.update(score, active):
                                    speaking = True; below = 0; events.append(("start", time.monotonic()))
                                    print("  [speech detected]", flush=True)
                            else:
                                below = below + 1 if score < .35 else 0
                                if below >= 16:
                                    speaking = False; below = 0; onset.reset(); events.append(("end", time.monotonic()))
                                    print("  [speech ended]", flush=True)
                except Exception as exc:
                    errors.append(str(exc))
            thread = threading.Thread(target=detect, daemon=True); thread.start()
            time.sleep(2)
            if recorder.poll() is not None or errors: raise RuntimeError("Microphone capture failed")
            print("Playback starting. Stay quiet.", flush=True)
            start = time.monotonic()
            playback_active.set()
            player = subprocess.Popen(["pw-play", "--target", "duplex_benchmark_sink", str(args.fixture.resolve())])
            def track_playback(proc):
                proc.wait()
                time.sleep(args.playback_tail_ms / 1000)
                playback_active.clear()
            threading.Thread(target=track_playback, args=(player,), daemon=True).start()
            for begin, end, prompt in WINDOWS:
                time.sleep(max(0, start + begin - time.monotonic()))
                print(f"SAY NOW: {prompt}", flush=True)
                time.sleep(max(0, start + end - time.monotonic()))
                print("Stay quiet.", flush=True)
            time.sleep(max(0, start + END_TIME - time.monotonic()))
            stop.set(); recorder.terminate(); recorder.wait(timeout=5); thread.join(timeout=3); recorder = None
            if player.poll() is None: player.terminate()
            player.wait(timeout=5); player = None
            if thread.is_alive() or errors: raise RuntimeError(f"Detection failed: {errors}")
            relative, false_starts, windows = evaluate(events, start)
            result = {"trial": trial, "quiet_false_starts": false_starts, "speech_windows": windows, "events": relative}
            results.append(result)
            hits = sum(w.get("new_start_in_window", False) for w in windows)
            ambiguous = sum(w.get("already_active_at_cue", False) for w in windows)
            print(f"Quiet-period starts: {false_starts}; windows with a new start: {hits}/{len(windows)}; already active at cue: {ambiguous}", flush=True)
        report = {"schema_version": "0.2", "experimental_reference_delay_ms": args.reference_delay_ms, "created_utc": datetime.now(timezone.utc).isoformat(), "device": "Raspberry Pi 4 / MU5000 / JBL Go 3", "fixture": str(args.fixture.resolve()), "detector": {"idle_threshold": 0.5, "idle_windows": 3, "playback_aware": args.playback_aware, "playback_threshold": args.playback_threshold, "playback_windows": args.playback_windows, "estimated_tail_ms": args.playback_tail_ms, "end_below": 0.35, "end_windows": 16}, "timing_note": "Event timestamps use local monotonic time at process delivery. Playback starts at process launch; cue-to-event includes human reaction and is not acoustic speech-onset latency. Prompted windows are not verified speech annotations.", "trials": results}
        outdir = ROOT / "benchmarks/results"; outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / f"interruption-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}.json"
        path.write_text(json.dumps(report, indent=2) + "\n")
        print(f"Results saved to {path}\nNo microphone audio was saved.", flush=True)
    finally:
        for p in (recorder, player):
            if p and p.poll() is None: p.terminate(); p.wait()
        module.terminate(); module.wait()

if __name__ == "__main__":
    main()
