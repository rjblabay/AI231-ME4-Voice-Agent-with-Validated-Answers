import asyncio
import unittest
from app.voice_audio_queue import enqueue_audio


class AudioQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_end_marker_waits_for_busy_consumer(self):
        queue = asyncio.Queue(maxsize=1)
        queue.put_nowait(b"audio")
        async def consume():
            await asyncio.sleep(0)
            await queue.get()
            await asyncio.sleep(1)
        sender = asyncio.create_task(consume())
        try:
            self.assertTrue(await enqueue_audio(queue, 12.5, sender, timeout=.1))
            self.assertEqual(await queue.get(), 12.5)
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    async def test_failed_consumer_or_full_queue_returns_recoverable_failure(self):
        queue = asyncio.Queue(maxsize=1)
        queue.put_nowait(b"audio")
        sender = asyncio.create_task(asyncio.sleep(1))
        try:
            self.assertFalse(await enqueue_audio(queue, 12.5, sender, timeout=.01))
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        self.assertFalse(await enqueue_audio(queue, b"next", sender, timeout=.01))
