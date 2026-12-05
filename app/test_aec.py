"""Run a temporary echo-cancellation speech test."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
from datetime import datetime
import time

root = Path(__file__).resolve().parent.parent
os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
args = (
    '{ capture.props = { target.object = "alsa_input.usb-mvsilcon_MU5000_usb_audio_20250226-00.mono-fallback" } '
    'playback.props = { target.object = "bluez_output.81_AF_29_0A_73_83.1" } '
    'source.props = { node.name = "duplex_test_source" } '
    'sink.props = { node.name = "duplex_test_sink" } }'
)
module = subprocess.Popen(["pw-cli"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
monitor = None
try:
    module.stdin.write("load-module libpipewire-module-echo-cancel " + args + "\n")
    module.stdin.flush()
    time.sleep(3)
    status = subprocess.run(["wpctl", "status"], capture_output=True, text=True, check=True).stdout
    if "duplex_test_source" not in status or "duplex_test_sink" not in status:
        raise RuntimeError("Could not create the echo-cancel test devices")
    monitor = subprocess.Popen([sys.executable, str(root / "app/vad_aec_monitor.py")])
    time.sleep(2)
    if monitor.poll() is not None:
        raise RuntimeError("Speech detector failed to start")
    silent = "--silent" in sys.argv[1:]
    mode = "Silent trial" if silent else "Playback starting"
    print(f"{datetime.now():%H:%M:%S} {mode}: stay quiet.", flush=True)
    def cue():
        time.sleep(10)
        print(f"{datetime.now():%H:%M:%S} SPEAK NOW.", flush=True)
    threading.Thread(target=cue, daemon=True).start()
    if silent:
        time.sleep(19)
    else:
        subprocess.run(["pw-play", "--target", "duplex_test_sink", str(root / "fixtures/piper-agent-speech.wav")], check=True)
    time.sleep(1)
except KeyboardInterrupt:
    print("\nTest stopped.", flush=True)
finally:
    if monitor and monitor.poll() is None:
        monitor.send_signal(signal.SIGINT)
        try: monitor.wait(timeout=3)
        except subprocess.TimeoutExpired: monitor.terminate(); monitor.wait()
    module.terminate()
    module.wait()
print("Test finished; temporary audio devices removed.", flush=True)
