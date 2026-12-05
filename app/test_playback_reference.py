"""Compare playback reference and microphone during a temporary AEC test."""
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import wave
import numpy as np
import onnxruntime as ort

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
MIC = "alsa_input.usb-mvsilcon_MU5000_usb_audio_20250226-00.mono-fallback"
SINK = "bluez_output.81_AF_29_0A_73_83.1"
ARGS = (f'{{ capture.props = {{ target.object = "{MIC}" }} playback.props = {{ target.object = "{SINK}" }} '
        'source.props = { node.name = "duplex_test_source" } sink.props = { node.name = "duplex_test_sink" } }')
RATE = 16000
module = subprocess.Popen(["pw-cli"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
recorders = []
try:
    module.stdin.write("load-module libpipewire-module-echo-cancel " + ARGS + "\n")
    module.stdin.flush()
    time.sleep(3)
    status = subprocess.run(["wpctl", "status"], capture_output=True, text=True, check=True).stdout
    if "duplex_test_source" not in status or "duplex_test_sink" not in status:
        raise RuntimeError("Could not create echo cancellation devices")
    with tempfile.TemporaryDirectory(prefix="playback-reference-") as tmp:
        paths = {name: Path(tmp) / f"{name}.wav" for name in ("raw", "aec", "reference")}
        def record(target, name, monitor=False):
            command = ["pw-record", "--target", target, "--rate", str(RATE), "--channels", "1", "--format", "s16"]
            if monitor: command += ["--properties", '{"stream.capture.sink":true}']
            return subprocess.Popen(command + [str(paths[name])], stderr=subprocess.PIPE)
        recorders = [record(MIC, "raw"), record("duplex_test_source", "aec"), record("duplex_test_sink", "reference", True)]
        time.sleep(3)
        for p in recorders:
            if p.poll() is not None: raise RuntimeError("Audio capture failed: " + p.stderr.read().decode(errors="replace"))
        print("Playback starting: stay quiet until SPEAK NOW.", flush=True)
        def cue():
            time.sleep(10)
            print("SPEAK NOW: speak twice over the message.", flush=True)
        threading.Thread(target=cue, daemon=True).start()
        subprocess.run(["pw-play", "--target", "duplex_test_sink", str(ROOT / "fixtures/piper-agent-speech.wav")], check=True)
        time.sleep(1)
        for p in recorders: p.terminate()
        for p in recorders: p.wait(timeout=5)
        recorders = []
        data = {}
        for name, path in paths.items():
            with wave.open(str(path), "rb") as f:
                if f.getframerate() != RATE or f.getnchannels() != 1 or f.getsampwidth() != 2:
                    raise RuntimeError(f"Unexpected format for {name}")
                data[name] = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float64) / 32768
        length = min(map(len, data.values()))
        if length < RATE * 18: raise RuntimeError("Audio capture too short")
        raw, aec, ref = (data[k][:length] for k in ("raw", "aec", "reference"))
        # Find relative offset using the quiet, playback-only part. Recording
        # processes start independently, so this is not a calibrated Bluetooth latency.
        start, stop = 4 * RATE, min(11 * RATE, length)
        x, y = raw[start:stop], ref[start:stop]
        nfft = 1 << (len(x) + len(y) - 1).bit_length()
        corr = np.fft.irfft(np.fft.rfft(x, nfft) * np.conj(np.fft.rfft(y, nfft)), nfft)
        bound = RATE * 2
        candidates = np.concatenate((corr[-bound:], corr[:bound + 1]))
        offset = int(np.argmax(np.abs(candidates))) - bound
        print(f"Estimated reference/mic alignment: {offset / RATE * 1000:.0f} ms (includes capture startup offsets).", flush=True)
        opt = ort.SessionOptions(); opt.intra_op_num_threads = 1; opt.inter_op_num_threads = 1
        session = ort.InferenceSession(str(ROOT / "models/silero_vad.onnx"), sess_options=opt, providers=["CPUExecutionProvider"])
        state = np.zeros((2, 1, 128), np.float32); context = np.zeros((1, 64), np.float32)
        scores = []
        for i in range(0, length - 511, 512):
            chunk = aec[i:i+512].astype(np.float32).reshape(1,512)
            inp = np.concatenate((context, chunk), axis=1)
            score, state = session.run(None, {"input": inp, "state": state, "sr": np.array(RATE, dtype=np.int64)})
            context = inp[:, -64:].copy(); scores.append(float(score.item()))
        print("Each line compares 1 second of raw mic to the delayed playback reference; AEC VAD is the fraction of speech-positive windows.")
        print("Approximate period markers assume capture startup differences are small.")
        for second in range(4, min(21, length // RATE - 1)):
            lo = second * RATE; hi = lo + RATE; rlo = lo - offset; rhi = hi - offset
            if rlo < 0 or rhi > length: continue
            a, b = raw[lo:hi], ref[rlo:rhi]
            denom = np.linalg.norm(a) * np.linalg.norm(b)
            match = abs(float(np.dot(a, b) / denom)) if denom > 1e-7 else 0.0
            subset = scores[lo // 512:hi // 512]
            positive = sum(v >= .5 for v in subset) / len(subset) if subset else 0
            print(f"{second-3:02d}s playback: reference match={match:.2f}, AEC speech-positive={positive:.0%}")
finally:
    for p in recorders:
        if p.poll() is None: p.terminate(); p.wait()
    module.terminate(); module.wait()
print("Temporary recordings and audio devices removed.")
