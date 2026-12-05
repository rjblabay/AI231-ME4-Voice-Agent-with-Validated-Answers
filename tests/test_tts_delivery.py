import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app.mcp import tts_server

class Context:
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass
    async def iter_bytes(self,chunk_size):
        yield b"\x01\x00"*160
class Client(Context):
    def __init__(self,**kwargs):
        self.tts=SimpleNamespace(with_streaming_response=SimpleNamespace(generate=lambda **kwargs:Context()))

class TTSDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_text_stream_reaches_done_without_websocket_finalization(self):
        def fn(name):
            value=getattr(tts_server,name)
            return getattr(value,"fn",value)
        with patch.dict("os.environ",{"CARTESIA_API_KEY":"test"}),patch.object(tts_server,"AsyncCartesia",Client):
            sid=(await fn("tts_stream_start")("A supported answer.","voice"))["stream_id"]
            try:
                first=await asyncio.wait_for(fn("tts_stream_next")(sid),1)
                self.assertEqual(first["status"],"audio")
                self.assertEqual((await asyncio.wait_for(fn("tts_stream_next")(sid),1))["status"],"done")
            finally:await fn("tts_stream_cancel")(sid)
