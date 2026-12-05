"""Record one short request, transcribe it, and speak a Gemini reply."""
import argparse
import asyncio
import io
import os
from pathlib import Path
import wave

from app.audio.pipewire import CaptureDevice
from app.gemini_piper import ROOT, ask_gemini, speak

DEFAULT_SOURCE = "alsa_input.usb-mvsilcon_MU5000_usb_audio_20250226-00.mono-fallback"


async def record_wav(device, seconds):
    await device.open()
    try:
        print(f"Speak now. Recording for {seconds} seconds...", flush=True)
        frames = []
        for _ in range(seconds * 50):
            frame = await asyncio.wait_for(device.read(), timeout=3)
            frames.append(frame.data)
    finally:
        await device.close()
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"".join(frames))
    return output.getvalue()


async def transcribe(audio, key, model):
    # Inline audio transcription: https://ai.google.dev/gemini-api/docs/generate-content/audio
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=key)
    try:
        response = await client.aio.models.generate_content(
            model=model,
            contents=["Transcribe only the speech in this recording. If there is no intelligible speech, reply exactly NO_SPEECH. Do not answer the speaker.",
                      types.Part.from_bytes(data=audio, mime_type="audio/wav")],
        )
        text = (response.text or "").strip()
        return "" if text.upper().strip(" .") == "NO_SPEECH" else text
    finally:
        await client.aio.aclose()


async def run_turn(audio, key, model, piper_python, voice, sink):
    print("Transcribing with Gemini...", flush=True)
    transcript = await transcribe(audio, key, model)
    if not transcript:
        raise RuntimeError("No speech was transcribed. Try again and speak clearly.")
    print("You:", transcript, flush=True)
    response = await ask_gemini(transcript, key, model)
    print("Gemini:", response, flush=True)
    await asyncio.to_thread(speak, response, piper_python, voice, sink)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="PipeWire microphone node name")
    parser.add_argument("--sink", default=None, help="PipeWire output node name")
    parser.add_argument("--seconds", type=int, default=5, choices=range(1, 16), metavar="1-15")
    parser.add_argument("--model", default=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    parser.add_argument("--voice", default=str(ROOT / "models/piper/en_US-lessac-medium.onnx"))
    parser.add_argument("--piper-python", default=str(ROOT / ".venv/bin/python"))
    args = parser.parse_args()
    key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not key:
        parser.error("Set GOOGLE_API_KEY in your environment.")
    if not Path(args.voice).is_file():
        parser.error("Piper voice model not found: " + args.voice)

    async def run():
        print("This records microphone audio and sends it to Google for transcription.", flush=True)
        input("Press Enter when ready to speak: ")
        audio = await record_wav(CaptureDevice(args.source), args.seconds)
        print("Recording stopped.", flush=True)
        await run_turn(audio, key, args.model, args.piper_python, args.voice, args.sink)

    asyncio.run(run())


if __name__ == "__main__":
    main()
