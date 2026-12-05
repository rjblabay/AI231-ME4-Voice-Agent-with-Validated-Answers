"""Live Silero VAD demonstration for the MU5000 microphone."""
from pathlib import Path
import argparse
import json
import subprocess
import numpy as np
import onnxruntime as ort

model = Path(__file__).resolve().parent.parent / "models" / "silero_vad.onnx"
options = ort.SessionOptions()
options.intra_op_num_threads = 1
options.inter_op_num_threads = 1
session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
state = np.zeros((2, 1, 128), dtype=np.float32)
context = np.zeros((1, 64), dtype=np.float32)
buffer = bytearray()
speaking = False
silent_windows = 0
parser = argparse.ArgumentParser(description="Monitor VAD on an explicit AEC source, or raw microphone for diagnostics.")
parser.add_argument("--source", default="duplex_test_source", help="PipeWire echo-cancelled source node name")
parser.add_argument("--raw-mic", action="store_true", help="Bypass AEC for diagnostic comparison")
args = parser.parse_args()
if args.raw_mic:
    command = ["arecord", "-q", "-D", "plughw:CARD=audio,DEV=0", "-t", "raw",
               "-f", "S16_LE", "-r", "16000", "-c", "1"]
else:
    nodes = json.loads(subprocess.run(["pw-dump"], check=True, capture_output=True, text=True).stdout)
    if not any(node.get("info", {}).get("props", {}).get("node.name") == args.source
               and node.get("info", {}).get("props", {}).get("media.class") == "Audio/Source"
               for node in nodes):
        raise SystemExit(f"AEC source {args.source!r} is unavailable; start the echo-cancel module first.")
    command = ["pw-record", "--target", args.source, "--rate", "16000",
               "--channels", "1", "--format", "s16", "--raw", "-"]
process = subprocess.Popen(command, stdout=subprocess.PIPE)
print("Listening for speech. Press Ctrl+C to stop.", flush=True)
try:
    while True:
        frame = process.stdout.read(640)
        if len(frame) != 640:
            raise RuntimeError("Microphone stream ended unexpectedly")
        buffer.extend(frame)
        while len(buffer) >= 1024:
            samples = np.frombuffer(bytes(buffer[:1024]), dtype="<i2").astype(np.float32) / 32768.0
            del buffer[:1024]
            model_input = np.concatenate((context, samples.reshape(1, 512)), axis=1)
            probability, state = session.run(None, {"input": model_input, "state": state, "sr": np.array(16000, dtype=np.int64)})
            context = model_input[:, -64:].copy()
            score = float(probability.item())
            if not speaking and score >= 0.5:
                speaking = True
                silent_windows = 0
                print("Speech started", flush=True)
            elif speaking:
                silent_windows = silent_windows + 1 if score < 0.35 else 0
                if silent_windows >= 16:
                    speaking = False
                    print("Speech ended", flush=True)
except KeyboardInterrupt:
    print("\nStopped.")
finally:
    process.terminate()
    process.wait()
