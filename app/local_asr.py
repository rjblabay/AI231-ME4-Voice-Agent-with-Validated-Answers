"""Transcribe a 16 kHz mono WAV from stdin with a local Vosk model."""
import argparse
import io
import json
import sys
import wave


def recognize_wav(audio, recognizer):
    segments = []
    with wave.open(io.BytesIO(audio), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) != (16000, 1, 2, "NONE"):
            raise ValueError("Expected uncompressed 16 kHz mono 16-bit WAV audio")
        while chunk := wav.readframes(4000):
            if recognizer.AcceptWaveform(chunk):
                segments.append(json.loads(recognizer.Result()).get("text", ""))
        segments.append(json.loads(recognizer.FinalResult()).get("text", ""))
    return " ".join(segment.strip() for segment in segments if segment.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    from vosk import KaldiRecognizer, Model, SetLogLevel
    # https://github.com/alphacep/vosk-api/blob/master/python/example/test_simple.py
    SetLogLevel(-1)
    recognizer = KaldiRecognizer(Model(args.model), 16000)
    print(recognize_wav(sys.stdin.buffer.read(), recognizer))


if __name__ == "__main__":
    main()
