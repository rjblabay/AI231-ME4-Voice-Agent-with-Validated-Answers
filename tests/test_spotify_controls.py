import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import app.mcp.spotify_server as spotify


class EmptyResponse:
    status = 202
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self): return b""


class SpotifyRequestTests(unittest.TestCase):
    def test_empty_successful_play_response_is_not_a_json_error(self):
        with tempfile.TemporaryDirectory() as folder:
            token = Path(folder) / "token.json"
            token.write_text(json.dumps({"access_token": "example", "expires_at": time.time() + 3600}))
            with patch.object(spotify, "TOKEN_FILE", token), patch.object(spotify, "urlopen", return_value=EmptyResponse()):
                self.assertEqual(spotify._spotify_request("me/player/play", "PUT"), (202, {}))


class SpotifyControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_timed_start_pauses_after_deadline(self):
        calls = []
        def request(path, method="GET"):
            calls.append((path, method))
            if path == "me/player/devices": return 200, {"devices": [{"id": "dev", "is_active": True}]}
            return 204, {}
        with patch.object(spotify, "_spotify_request", request):
            await spotify.spotify_start_timed(1)
            await asyncio.sleep(1.2)
            self.assertEqual(sum("/pause?" in path for path, _ in calls), 1)

    async def test_timed_start_returns_before_pause_and_pause_cancels_timer(self):
        calls = []
        def request(path, method="GET"):
            calls.append((path, method))
            if path == "me/player/devices": return 200, {"devices": [{"id": "dev", "is_active": True}]}
            return 204, {}
        with patch.object(spotify, "_spotify_request", request):
            result = await spotify.spotify_start_timed(5)
            self.assertEqual(result["status"], "playing")
            self.assertFalse(any("/pause?" in path for path, _ in calls))
            await spotify.spotify_control("pause")
            self.assertIsNone(spotify._timed_pause_task)
            self.assertEqual(sum("/pause?" in path for path, _ in calls), 1)
    async def test_play_for_pauses_even_when_cancelled(self):
        calls = []
        def request(path, method="GET"):
            calls.append((path, method))
            if path == "me/player/devices":
                return 200, {"devices": [{"id": "dev", "name": "test", "is_active": True}]}
            return 202, {}

        with patch.object(spotify, "_spotify_request", request):
            task = asyncio.create_task(spotify.spotify_play_for(30))
            for _ in range(100):
                if any("/play?" in path for path, _ in calls): break
                await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            for _ in range(100):
                if any("/pause?" in path for path, _ in calls): break
                await asyncio.sleep(0.01)
        self.assertTrue(any("/pause?" in path for path, _ in calls))

    async def test_next_shuffle_and_forward_use_correct_endpoints(self):
        calls = []
        def request(path, method="GET"):
            calls.append((path, method))
            if path == "me/player/devices": return 200, {"devices": [{"id": "dev", "is_active": True}]}
            if path == "me/player": return 200, {"progress_ms": 20000, "item": {"duration_ms": 90000}}
            return 204, {}
        with patch.object(spotify, "_spotify_request", request):
            await spotify.spotify_control("next")
            await spotify.spotify_control("shuffle_on")
            await spotify.spotify_control("forward", seconds=10)
        self.assertIn(("me/player/next?device_id=dev", "POST"), calls)
        self.assertIn(("me/player/shuffle?device_id=dev&state=true", "PUT"), calls)
        self.assertIn(("me/player/seek?device_id=dev&position_ms=30000", "PUT"), calls)
