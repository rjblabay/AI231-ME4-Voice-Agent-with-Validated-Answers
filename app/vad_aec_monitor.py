"""Live Silero VAD demonstration for the MU5000 microphone."""
from datetime import datetime
from pathlib import Path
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
speech_windows = 0
silent_windows = 0
peak_rms = 0.0
peak_score = 0.0
process = subprocess.Popen(
    ["pw-record", "--target", "duplex_test_source", "--rate", "16000",
     "--channels", "1", "--format", "s16", "--raw", "-"], stdout=subprocess.PIPE
)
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
            rms = float(np.sqrt(np.mean(samples * samples))) * 32768
            if speaking:
                peak_rms = max(peak_rms, rms)
                peak_score = max(peak_score, score)
            if not speaking:
                speech_windows = speech_windows + 1 if score >= 0.5 else 0
            if not speaking and speech_windows >= 3:
                speaking = True
                speech_windows = 0
                silent_windows = 0
                peak_rms = rms
                peak_score = score
                print(f"{datetime.now():%H:%M:%S} Speech started (score={score:.2f}, RMS={rms:.0f})", flush=True)
            elif speaking:
                silent_windows = silent_windows + 1 if score < 0.35 else 0
                if silent_windows >= 16:
                    speaking = False
                    print(f"{datetime.now():%H:%M:%S} Speech ended (peak score={peak_score:.2f}, peak RMS={peak_rms:.0f})", flush=True)
except KeyboardInterrupt:
    print("\nStopped.")
finally:
    process.terminate()
    process.wait()
