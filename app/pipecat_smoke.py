"""Run a local Pipecat pipeline without devices, providers, or credentials."""
import asyncio

from pipecat.frames.frames import EndFrame, TextFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.workers.runner import WorkerRunner


class FakeResponse(FrameProcessor):
    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TextFrame):
            frame = TextFrame(f"Echo: {frame.text}")
        await self.push_frame(frame, direction)


class CollectText(FrameProcessor):
    def __init__(self):
        super().__init__()
        self.messages = []

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TextFrame):
            self.messages.append(frame.text)
        await self.push_frame(frame, direction)


async def main():
    output = CollectText()
    worker = PipelineWorker(
        Pipeline([FakeResponse(), output]),
        enable_rtvi=False,
        enable_turn_tracking=False,
        idle_timeout_secs=10,
    )
    await worker.queue_frames([TextFrame("hello"), EndFrame()])
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    await asyncio.wait_for(runner.run(), timeout=20)
    if output.messages != ["Echo: hello"]:
        raise RuntimeError(f"Unexpected pipeline output: {output.messages!r}")
    print("Pipecat smoke test passed: Echo: hello")


if __name__ == "__main__":
    asyncio.run(main())
