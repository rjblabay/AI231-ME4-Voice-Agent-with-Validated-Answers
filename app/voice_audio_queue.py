"""Bounded ASR queue pressure must abort a turn, not the microphone session."""
import asyncio


async def enqueue_audio(queue, item, sender, timeout=.5):
    if sender.done():
        return False
    try:
        await asyncio.wait_for(queue.put(item), timeout)
        return True
    except asyncio.TimeoutError:
        return False
