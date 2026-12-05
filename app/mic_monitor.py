import math
import struct
import subprocess
import time

FRAME_SAMPLES = 320
FRAME_BYTES = FRAME_SAMPLES * 2

process = subprocess.Popen(
    ["arecord", "-q", "-D", "plughw:CARD=audio,DEV=0", "-t", "raw",
     "-f", "S16_LE", "-r", "16000", "-c", "1"],
    stdout=subprocess.PIPE,
)
print("Listening at 16 kHz, mono, 20 ms frames. Press Ctrl+C to stop.", flush=True)
try:
    count = 0
    while True:
        frame = process.stdout.read(FRAME_BYTES)
        if len(frame) != FRAME_BYTES:
            raise RuntimeError("Microphone stream ended unexpectedly")
        samples = struct.unpack("<320h", frame)
        rms = math.sqrt(sum(sample * sample for sample in samples) / FRAME_SAMPLES)
        count += 1
        if count % 10 == 0:
            print("\rRMS: %7.0f  %-40s" % (rms, "#" * min(int(rms / 250), 40)), end="", flush=True)
except KeyboardInterrupt:
    print("\nStopped.")
finally:
    process.terminate()
    process.wait()
