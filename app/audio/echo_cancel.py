"""Own a temporary PipeWire WebRTC echo-cancellation module for a session."""
import asyncio
import re

from app.audio.pipewire import _check_target, _terminate

SOURCE = "me3_voice_aec_source"
SINK = "me3_voice_aec_sink"


class EchoCanceller:
    def __init__(self, microphone, speaker):
        if not all(re.fullmatch(r"[A-Za-z0-9_.:-]+", name) for name in (microphone, speaker)):
            raise ValueError("Invalid PipeWire node name")
        self.microphone = microphone
        self.speaker = speaker
        self.proc = None

    async def open(self):
        await _check_target(self.microphone, "Audio/Source")
        await _check_target(self.speaker, "Audio/Sink")
        try:
            await _check_target(SOURCE, "Audio/Source")
        except RuntimeError:
            pass
        else:
            raise RuntimeError("An ME3 echo-cancellation source already exists; stop the other voice session")
        self.proc = await asyncio.create_subprocess_exec("pw-cli", stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        args = (f'{{ capture.props = {{ target.object = "{self.microphone}" }} '
                f'playback.props = {{ target.object = "{self.speaker}" }} '
                f'source.props = {{ node.name = "{SOURCE}" }} sink.props = {{ node.name = "{SINK}" }} }}')
        self.proc.stdin.write(("load-module libpipewire-module-echo-cancel " + args + "\n").encode())
        await self.proc.stdin.drain()
        try:
            for _ in range(50):
                if self.proc.returncode is not None:
                    raise RuntimeError("PipeWire echo-cancellation process exited")
                try:
                    await _check_target(SOURCE, "Audio/Source")
                    await _check_target(SINK, "Audio/Sink")
                    return
                except RuntimeError:
                    await asyncio.sleep(0.1)
            raise RuntimeError("PipeWire echo-cancellation devices did not appear")
        except BaseException:
            await self.close()
            raise

    async def close(self):
        await _terminate(self.proc)
        self.proc = None
