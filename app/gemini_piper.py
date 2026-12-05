"""Typed Gemini prompt and local Piper playback; not a full voice loop."""
import argparse
import asyncio
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent


def speak(text, piper_python, voice, sink):
    # Piper CLI accepts text on stdin and writes a WAV file.
    # https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/CLI.md
    with tempfile.TemporaryDirectory(prefix="gemini-piper-") as directory:
        audio = str(Path(directory) / "reply.wav")
        subprocess.run([str(piper_python), "-m", "piper", "--model", str(voice),
                        "--output-file", audio], input=text, text=True, check=True)
        command = ["pw-play"]
        if sink:
            command += ["--target", sink]
        subprocess.run(command + [audio], check=True)


async def ask_gemini(prompt, key, model):
    # One-shot Pipecat inference, not the streaming pipeline.
    # https://docs.pipecat.ai/api-reference/server/services/llm/google
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.services.google.llm import GoogleLLMService

    service = GoogleLLMService(
        api_key=key,
        settings=GoogleLLMService.Settings(
            model=model,
            system_instruction="Respond conversationally and briefly for spoken playback.",
        ),
    )
    response = await service.run_inference(LLMContext(messages=[{"role": "user", "content": prompt}]))
    if not response or not response.strip():
        raise RuntimeError("Gemini returned an empty response.")
    return response.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", help="Text to send to Gemini")
    parser.add_argument("--model", default=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    parser.add_argument("--voice", default=str(ROOT / "models/piper/en_US-lessac-medium.onnx"))
    parser.add_argument("--piper-python", default=str(ROOT / ".venv/bin/python"))
    parser.add_argument("--sink", default=None, help="PipeWire sink name; defaults to system output")
    args = parser.parse_args()
    key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not key:
        parser.error("Set GOOGLE_API_KEY in your environment.")
    if not Path(args.voice).is_file():
        parser.error("Piper voice model not found: " + args.voice)
    response = asyncio.run(ask_gemini(args.prompt, key, args.model))
    print("Gemini:", response, flush=True)
    speak(response, args.piper_python, args.voice, args.sink)


if __name__ == "__main__":
    main()
