"""Explicit PipeWire raw PCM devices. Frame timestamps are delivery timestamps."""
import asyncio
import json
import time
from app.audio.playback_queue import PlaybackQueue
from app.contracts.audio import AudioFrame

async def _check_target(name, media_class):
    if not isinstance(name,str) or not name or name == "0":
        raise ValueError("an explicit PipeWire node name is required")
    proc=await asyncio.create_subprocess_exec("pw-dump",stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    out,err=await proc.communicate()
    if proc.returncode: raise RuntimeError("pw-dump failed: "+err.decode(errors="replace"))
    nodes=json.loads(out)
    if not any(n.get("info",{}).get("props",{}).get("node.name")==name
               and n.get("info",{}).get("props",{}).get("media.class")==media_class for n in nodes):
        raise RuntimeError(f"PipeWire {media_class} node {name!r} is unavailable")

async def _terminate(proc):
    if proc and proc.returncode is None:
        try: proc.terminate()
        except ProcessLookupError: pass
        try: await asyncio.wait_for(proc.wait(),timeout=3)
        except asyncio.TimeoutError:
            try: proc.kill()
            except ProcessLookupError: pass
            await proc.wait()

class CaptureDevice:
    """16 kHz mono S16_LE capture, 20 ms frames; caller must reopen on failure."""
    def __init__(self, source, *, recorder=None, spawn=asyncio.create_subprocess_exec, check_target=_check_target):
        self.source=source; self.recorder=recorder; self._spawn=spawn; self._check=check_target; self._proc=None; self._first=False

    async def open(self):
        if self._proc is not None: raise RuntimeError("capture already open")
        await self._check(self.source,"Audio/Source")
        self._proc=await self._spawn("stdbuf","-o0","pw-record","--target",self.source,"--latency","20ms","--rate","16000","--channels","1","--format","s16","--raw","-",stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        self._first=False
        if self.recorder: self.recorder.emit(component="capture",event="mic_stream_opened",payload={"source":self.source})

    async def read(self):
        if self._proc is None: raise RuntimeError("capture is not open")
        try:
            data=await self._proc.stdout.readexactly(640)
        except asyncio.IncompleteReadError as exc:
            if self.recorder: self.recorder.emit(component="capture",event="error",payload={"code":"capture_stream_ended"})
            raise RuntimeError("capture stream ended; close and reopen") from exc
        frame=AudioFrame(data=data,monotonic_ns=time.monotonic_ns())
        if not self._first:
            self._first=True
            if self.recorder: self.recorder.emit(component="capture",event="mic_first_frame",payload={"delivery_monotonic_ns":frame.monotonic_ns})
        return frame

    async def close(self):
        proc,self._proc=self._proc,None
        await _terminate(proc)

class PlaybackDevice:
    """Bounded 16 kHz mono PCM queue. Cancel discards queue and stops pw-play.

    Device/Bluetooth buffers may remain audible after process termination.
    No audible-flush or speaker-first-sample event is asserted here.
    """
    def __init__(self, sink, *, recorder=None, max_chunks=64, spawn=asyncio.create_subprocess_exec, check_target=_check_target):
        self.sink=sink; self.recorder=recorder; self._spawn=spawn; self._check=check_target
        self._queue=PlaybackQueue(max_chunks); self._proc=None; self._generation=None
        self._worker=None; self._wake=asyncio.Event(); self._finishing=False

    async def start(self):
        if self._proc is not None: raise RuntimeError("playback already active")
        await self._check(self.sink,"Audio/Sink")
        proc=await self._spawn("pw-play","--target",self.sink,"--rate","16000","--channels","1","--format","s16","--raw","-",stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
        self._proc=proc; self._generation=self._queue.start(); self._finishing=False
        self._worker=asyncio.create_task(self._run())
        return self._generation

    async def write(self, generation_id, data):
        if generation_id != self._generation or self._finishing: raise ValueError("inactive playback generation")
        if not isinstance(data,bytes) or not data or len(data)%2: raise ValueError("PCM must contain complete 16-bit samples")
        if self._worker.done(): await self._worker
        if not self._queue.enqueue(generation_id,data): raise ValueError("inactive playback generation")
        self._wake.set()

    async def _run(self):
        try:
            while True:
                chunk=self._queue.take()
                if chunk is not None:
                    self._proc.stdin.write(chunk.data)
                    await self._proc.stdin.drain()
                    continue
                if self._finishing: break
                self._wake.clear()
                await self._wake.wait()
            self._proc.stdin.close()
            code=await self._proc.wait()
            if code: raise RuntimeError(f"playback process exited with status {code}")
        except Exception:
            if self.recorder: self.recorder.emit(component="playback",event="error",generation_id=str(self._generation),payload={"code":"playback_stream_failed"})
            raise

    async def finish(self, generation_id):
        if generation_id != self._generation or self._finishing: raise ValueError("inactive playback generation")
        self._finishing=True; self._wake.set()
        try:
            await self._worker
            self._queue.finish(generation_id)
        except BaseException:
            self._queue.cancel(generation_id)
            await _terminate(self._proc)
            raise
        finally:
            self._proc=None; self._worker=None; self._generation=None; self._finishing=False

    async def cancel(self, generation_id):
        if generation_id != self._generation: return
        self._queue.cancel(generation_id)
        if self.recorder: self.recorder.emit(component="playback",event="cancel_requested",generation_id=str(generation_id))
        await _terminate(self._proc)
        if self._worker:
            self._worker.cancel()
            try: await self._worker
            except (asyncio.CancelledError, BrokenPipeError, ConnectionResetError): pass
        self._proc=None; self._worker=None; self._generation=None; self._finishing=False

    async def close(self):
        if self._generation is not None: await self.cancel(self._generation)
