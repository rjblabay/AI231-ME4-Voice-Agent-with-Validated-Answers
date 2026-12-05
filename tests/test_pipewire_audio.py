import asyncio
import unittest
from app.audio.pipewire import CaptureDevice, PlaybackDevice

class Reader:
    async def readexactly(self, n): return b"\x00"*n

class Pipe:
    def __init__(self): self.chunks=[]; self.closed=False
    def write(self, data): self.chunks.append(data)
    async def drain(self): await asyncio.sleep(0)
    def close(self): self.closed=True

class Proc:
    def __init__(self, capture=False):
        self.stdout=Reader() if capture else None; self.stdin=None if capture else Pipe()
        self.returncode=None; self.done=asyncio.Event()
    def terminate(self): self.returncode=0; self.done.set()
    def kill(self): self.terminate()
    async def wait(self):
        if self.stdin and self.stdin.closed: self.terminate()
        await self.done.wait()
        return self.returncode

class AudioTests(unittest.IsolatedAsyncioTestCase):
    async def test_capture_frames_and_reopen(self):
        calls=[]
        async def factory(*args, **kwargs):
            calls.append(args); return Proc(capture=True)
        async def check(*args): pass
        c=CaptureDevice("aec",spawn=factory,check_target=check)
        await c.open()
        frame=await c.read()
        self.assertEqual(len(frame.data),640)
        self.assertGreater(frame.monotonic_ns,0)
        await c.close()
        await c.open()
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0][:3], ("stdbuf", "-o0", "pw-record"))
        self.assertIn("20ms", calls[0])
        await c.close()

    async def test_playback_rejects_stale_generation_after_cancel(self):
        proc=Proc()
        async def factory(*args, **kwargs): return proc
        async def check(*args): pass
        p=PlaybackDevice("sink",spawn=factory,check_target=check,max_chunks=2)
        gen=await p.start()
        await p.write(gen,b"\x00\x00")
        await p.cancel(gen)
        with self.assertRaises(ValueError): await p.write(gen,b"\x00\x00")
        self.assertIsNotNone(proc.returncode)
        await p.close()

    async def test_invalid_frame_size_rejected(self):
        async def factory(*args, **kwargs): return Proc()
        async def check(*args): pass
        p=PlaybackDevice("sink",spawn=factory,check_target=check)
        gen=await p.start()
        with self.assertRaises(ValueError): await p.write(gen,b"x")
        await p.cancel(gen)
