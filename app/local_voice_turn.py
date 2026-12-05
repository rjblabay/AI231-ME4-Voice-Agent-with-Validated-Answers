"""Single recorded turn with local Vosk ASR, Gemini, and local Piper."""
import argparse
import asyncio
import os
from pathlib import Path

from app.audio.pipewire import CaptureDevice
from app.gemini_piper import ROOT, ask_gemini, speak
from app.voice_turn import DEFAULT_SOURCE, record_wav


async def transcribe_local(audio, python, model):
    env = os.environ.copy()
    env.pop("GOOGLE_API_KEY", None)
    proc = await asyncio.create_subprocess_exec(
        str(python), "-m", "app.local_asr", "--model", str(model),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, env=env,
        cwd=str(ROOT),
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(audio), timeout=120)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    if proc.returncode:
        raise RuntimeError(f"Local ASR exited with status {proc.returncode}")
    return output.decode("utf-8").strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=DEFAULT_SOURCE)
    parser.add_argument("--sink", default=None)
    parser.add_argument("--seconds", type=int, default=5, choices=range(1, 16), metavar="1-15")
    parser.add_argument("--model", default=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    parser.add_argument("--asr-model", default=str(ROOT / "models/vosk/vosk-model-small-en-us-0.15"))
    parser.add_argument("--asr-python", default=str(ROOT / ".venv-asr/bin/python"))
    parser.add_argument("--voice", default=str(ROOT / "models/piper/en_US-lessac-medium.onnx"))
    parser.add_argument("--piper-python", default=str(ROOT / ".venv/bin/python"))
    parser.add_argument("--transcribe-only", action="store_true", help="Do not call Gemini or play a reply")
    args = parser.parse_args()
    key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not args.transcribe_only and not key:
        parser.error("Set GOOGLE_API_KEY in your environment.")
    if not Path(args.asr_model).is_dir():
        parser.error("Vosk model directory not found: " + args.asr_model)
    if not Path(args.asr_python).is_file():
        parser.error("Vosk Python not found: " + args.asr_python)
    if not args.transcribe_only and not Path(args.voice).is_file():
        parser.error("Piper voice model not found: " + args.voice)

    async def run():
        input("Press Enter when ready to speak: ")
        audio = await record_wav(CaptureDevice(args.source), args.seconds)
        print("Recording stopped. Transcribing locally...", flush=True)
        transcript = await transcribe_local(audio, args.asr_python, args.asr_model)
        if not transcript:
            raise RuntimeError("No speech was transcribed. Try again and speak clearly.")
        print("You:", transcript, flush=True)
        if not args.transcribe_only:
            response = await ask_gemini(transcript, key, args.model)
            print("Gemini:", response, flush=True)
            await asyncio.to_thread(speak, response, args.piper_python, args.voice, args.sink)

    asyncio.run(run())


if __name__ == "__main__":
    main()
