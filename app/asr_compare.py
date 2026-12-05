"""Compare local recognizers on one microphone recording."""
import argparse
import asyncio
import io
import math
import os
from pathlib import Path
import struct
import tempfile
import time
import wave

from app.audio.pipewire import CaptureDevice
from app.gemini_piper import ROOT
from app.local_voice_turn import transcribe_local
from app.voice_turn import DEFAULT_SOURCE, record_wav


def audio_levels(audio):
    with wave.open(io.BytesIO(audio), "rb") as wav:
        raw = wav.readframes(wav.getnframes())
    samples = [sample[0] for sample in struct.iter_unpack("<h", raw)]
    if not samples:
        raise ValueError("Empty microphone recording")
    return (max(abs(sample) for sample in samples),
            math.sqrt(sum(sample * sample for sample in samples) / len(samples)),
            sum(abs(sample) >= 32760 for sample in samples))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=DEFAULT_SOURCE)
    parser.add_argument("--seconds", type=int, default=5, choices=range(1, 16), metavar="1-15")
    args = parser.parse_args()
    binary = ROOT / "tools/whisper/whisper-cli"
    whisper_model = ROOT / "models/whisper/ggml-base.en.bin"
    vosk_model = ROOT / "models/vosk/vosk-model-small-en-us-0.15"
    for path in (binary, whisper_model, vosk_model):
        if not path.exists():
            parser.error(f"Required recognizer file is missing: {path}")
    input("Press Enter when ready to speak: ")
    audio = await record_wav(CaptureDevice(args.source), args.seconds)
    peak, rms, clipped = audio_levels(audio)
    print(f"Recording stopped. Peak: {peak}/32768; RMS: {rms:.0f}/32768; clipped samples: {clipped}.", flush=True)
    start = time.monotonic()
    vosk_text = await transcribe_local(audio, ROOT / ".venv-asr/bin/python", vosk_model)
    print(f"Vosk ({time.monotonic()-start:.1f}s): {vosk_text or '[no speech]'}", flush=True)
    # whisper.cpp reads 16-bit WAV files: https://github.com/ggml-org/whisper.cpp#quick-start
    with tempfile.TemporaryDirectory(prefix="asr-compare-") as directory:
        wav = Path(directory) / "input.wav"
        wav.write_bytes(audio)
        output = Path(directory) / "result"
        env = os.environ.copy()
        env.pop("GOOGLE_API_KEY", None)
        env["LD_LIBRARY_PATH"] = str(binary.parent) + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
        start = time.monotonic()
        proc = await asyncio.create_subprocess_exec(str(binary), "-m", str(whisper_model), "-f", str(wav), "-l", "en", "-t", "3", "-otxt", "-of", str(output), stdout=asyncio.subprocess.DEVNULL, env=env)
        try:
            await asyncio.wait_for(proc.wait(), timeout=180)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        if proc.returncode:
            raise RuntimeError(f"Whisper exited with status {proc.returncode}")
        transcript = output.with_suffix(".txt").read_text().strip()
        print(f"Whisper ({time.monotonic()-start:.1f}s): {transcript or '[no speech]'}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
