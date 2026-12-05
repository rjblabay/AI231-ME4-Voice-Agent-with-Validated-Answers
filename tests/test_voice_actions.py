import json
import unittest
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from app.live_voice import conversation, spotify_action_requested, upload_was_requested, workspace_change_was_requested, private_publish_was_requested
from app.voice_publish import parse_private_upload, resolve_workspace_filename


class FakePlayback:
    async def start(self): return 1
    async def write(self, generation, data): pass
    async def finish(self, generation): pass
    async def cancel(self, generation): pass


class FakeClient:
    def __init__(self, url): self.url = url
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass


class FakeAgent:
    def __init__(self, name, payload): self.name, self.payload = name, payload
    async def process_task(self, prompt, stream_callback, tool_result_callback):
        tool_result_callback(self.name, json.dumps(self.payload))
        return "Proposed."


class NoAgent:
    async def process_task(self, *args, **kwargs):
        raise AssertionError("Direct Telegram requests must bypass model decisions")


class VoiceActionsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        event_patch = patch("app.live_voice.dashboard_event")
        event_patch.start()
        self.addCleanup(event_patch.stop)

    def test_workspace_filename_speech_variants(self):
        proposal = {"operation": "create_file", "path": "notes.txt", "destination": "", "content": "hello", "old_text": ""}
        self.assertTrue(workspace_change_was_requested("create file notes. txt with content hello.", proposal))
        self.assertTrue(workspace_change_was_requested("create file notes t x t with content hello.", proposal))
        self.assertFalse(workspace_change_was_requested("create file mynotes t x t with content hello.", proposal))
        self.assertFalse(workspace_change_was_requested("create file notes t x t with content goodbye.", proposal))

    def test_delete_final_punctuation_and_context(self):
        proposal = {"operation": "delete_file", "path": "notes.txt", "destination": "", "content": "", "old_text": ""}
        self.assertTrue(workspace_change_was_requested("delete file notes. txt.", proposal))
        self.assertTrue(workspace_change_was_requested("delete that.", proposal, "notes.txt"))
        self.assertFalse(workspace_change_was_requested("delete that.", proposal, "other.txt"))
        self.assertFalse(workspace_change_was_requested("delete file notes.txt.bak", proposal))

    def test_generated_file_content_and_website_request(self):
        proposal = {"operation": "create_file", "path": "tarantula.html", "destination": "", "content": "<html><h1>Tarantulas</h1></html>", "old_text": ""}
        self.assertTrue(workspace_change_was_requested("Create a website about tarantulas", proposal))
        self.assertTrue(workspace_change_was_requested("Write a tarantula page in tarantula dot html", proposal))
        self.assertTrue(workspace_change_was_requested("right tarantula dot HTML", proposal))
        self.assertFalse(workspace_change_was_requested("How do I create a website about tarantulas?", proposal))
        self.assertFalse(workspace_change_was_requested("Create file tarantula dot html with content hello", proposal))
        other = {**proposal, "path": "notes.txt"}
        self.assertFalse(workspace_change_was_requested("Create a website about tarantulas", other))

    async def test_unexecuted_file_claim_is_not_spoken(self):
        class ClaimWithoutTool:
            async def process_task(self, prompt, stream_callback, tool_result_callback):
                stream_callback("I created the file.", "I created the file.")
                return "I created the file."
        spoken = []
        async def fake_tool(client, name, args):
            if name == "tts_stream_start":
                spoken.append(args["text"])
                return {"stream_id": "s"}
            if name == "tts_stream_next": return {"status": "done"}
            raise AssertionError(name)
        with patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient):
            await conversation(ClaimWithoutTool(), None, FakePlayback(), None, None, "v", transcript="Create a website about tarantulas", output_state={"playing": False, "tail_until": 0})
        self.assertEqual(spoken, ["I couldn't complete that file operation. Please try again."])

    async def test_workspace_action_requires_matching_request(self):
        events, fake_tool = self.setup_tools()
        proposal = {"action": "workspace_change", "operation": "create_file", "path": "test.txt",
                    "destination": "", "content": "hello", "old_text": "", "expected_sha256": ""}
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"ME3_FILE_WORKSPACE": root}), patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"):
            agent = FakeAgent("propose_workspace_change", proposal)
            await conversation(agent, None, FakePlayback(), None, None, "v", transcript="What is the weather?", output_state={"playing": False, "tail_until": 0})
            self.assertFalse((Path(root) / "test.txt").exists())
            await conversation(agent, None, FakePlayback(), None, None, "v", transcript="Create file test.txt with hello", output_state={"playing": False, "tail_until": 0})
            self.assertEqual((Path(root) / "test.txt").read_text(), "hello")

    def setup_tools(self):
        events = []
        async def fake_tool(client, name, args):
            events.append((name, args))
            if name == "tts_stream_start": return {"stream_id": "s"}
            if name == "tts_stream_next":
                count = sum(n == "tts_stream_next" for n, _ in events)
                return {"status": "audio", "audio_base64": "AAA="} if count % 2 else {"status": "done"}
            if name == "send_telegram_message": return {"status": "sent"}
            if name in ("spotify_play_for", "spotify_start_timed", "spotify_control"): return {"status": "accepted"}
            raise AssertionError(name)
        return events, fake_tool

    async def test_explicit_message_sends_once_without_confirmation(self):
        events, fake_tool = self.setup_tools()
        state = {"playing": False, "tail_until": 0}
        with patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"), patch.dict("os.environ", {"TELEGRAM_ALLOWED_CHAT_IDS": "123"}):
            await conversation(NoAgent(), None, FakePlayback(), None, None, "v", transcript="send a message saying Spider-Man.", output_state=state)
            await conversation(NoAgent(), None, FakePlayback(), None, None, "v", transcript="send a message saying Spider-Man.", output_state=state)
        sends = [a for n, a in events if n == "send_telegram_message"]
        self.assertEqual(sends, [{"chat_id": "123", "text": "Spider-Man.", "confirmed": True}])

    async def test_ambiguous_message_asks_and_uses_followup(self):
        events, fake_tool = self.setup_tools()
        state = {"playing": False, "tail_until": 0}
        with patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"), patch.dict("os.environ", {"TELEGRAM_ALLOWED_CHAT_IDS": "123"}):
            await conversation(NoAgent(), None, FakePlayback(), None, None, "v", transcript="send me a message", output_state=state)
            self.assertFalse(any(n == "send_telegram_message" for n, _ in events))
            await conversation(NoAgent(), None, FakePlayback(), None, None, "v", transcript="Good morning.", output_state=state)
        self.assertEqual([a["text"] for n, a in events if n == "send_telegram_message"], ["Good morning."])

    async def test_overlap_does_not_send_and_keeps_draft(self):
        events, fake_tool = self.setup_tools()
        state = {"playing": False, "tail_until": 0}
        with patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"), patch.dict("os.environ", {"TELEGRAM_ALLOWED_CHAT_IDS": "123"}):
            await conversation(NoAgent(), None, FakePlayback(), None, None, "v", transcript="send a message saying hello", output_state=state, started_during_playback=True)
        self.assertFalse(any(n == "send_telegram_message" for n, _ in events))
        self.assertIn("awaiting_telegram_text", state)

    async def test_failed_telegram_send_is_not_retried(self):
        events, base_tool = self.setup_tools()
        async def failing_tool(client, name, args):
            if name == "send_telegram_message":
                events.append((name, args))
                raise TimeoutError("uncertain result")
            return await base_tool(client, name, args)
        state = {"playing": False, "tail_until": 0}
        with patch("app.live_voice.tool", failing_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"), patch.dict("os.environ", {"TELEGRAM_ALLOWED_CHAT_IDS": "123"}):
            await conversation(NoAgent(), None, FakePlayback(), None, None, "v", transcript="send a message saying hello", output_state=state)
            await conversation(NoAgent(), None, FakePlayback(), None, None, "v", transcript="send a message saying hello", output_state=state)
        self.assertEqual(len([n for n, _ in events if n == "send_telegram_message"]), 1)

    async def test_explicit_other_telegram_recipient_not_treated_as_message(self):
        from app.live_voice import telegram_message_request
        self.assertIsNone(telegram_message_request("send a message to Alice saying hello"))

    async def test_spotify_executes_once_only_for_explicit_request(self):
        events, fake_tool = self.setup_tools()
        proposal = {"action": "spotify_control", "control": "next", "seconds": 10, "volume_percent": 50}
        agent = FakeAgent("propose_spotify_control", proposal)
        with patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"):
            await conversation(agent, None, FakePlayback(), None, None, "v", transcript="skip the next song", output_state={"playing": False, "tail_until": 0})
            await conversation(agent, None, FakePlayback(), None, None, "v", transcript="what is the weather", output_state={"playing": False, "tail_until": 0})
        self.assertEqual(len([a for n, a in events if n == "spotify_control"]), 1)

    async def test_timed_play_uses_independent_service_timer(self):
        events, fake_tool = self.setup_tools()
        proposal = {"action": "spotify_play", "duration_seconds": 10}
        with patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"):
            await conversation(FakeAgent("propose_spotify_play", proposal), None, FakePlayback(), None, None, "v", transcript="play music for 10 seconds", output_state={"playing": False, "tail_until": 0})
        self.assertEqual([args for name, args in events if name == "spotify_start_timed"], [{"duration_seconds": 10}])

    async def test_spotify_proposal_from_playback_overlap_does_not_execute(self):
        events, fake_tool = self.setup_tools()
        proposal = {"action": "spotify_control", "control": "next", "seconds": 10, "volume_percent": 50}
        with patch("app.live_voice.tool", fake_tool), patch("app.live_voice.Client", FakeClient), patch("app.live_voice.audit_action"):
            await conversation(FakeAgent("propose_spotify_control", proposal), None, FakePlayback(), None, None, "v", transcript="skip the next song", output_state={"playing": False, "tail_until": 0}, started_during_playback=True)
        self.assertFalse(any(name == "spotify_control" for name, _ in events))

    def test_upload_needs_exact_service_repo_and_paths(self):
        proposal = {"service": "github", "repository": "user/repo", "source_filename": "a.txt", "destination_path": "notes/a.txt"}
        self.assertTrue(upload_was_requested("Upload a.txt to github user/repo as notes/a.txt", proposal))
        self.assertFalse(upload_was_requested("Read user/repo a.txt from github", proposal))
        self.assertFalse(upload_was_requested("Upload a.txt to github user/repo as other.txt", proposal))
        self.assertFalse(upload_was_requested("How do I upload a.txt to github user/repo as notes/a.txt?", proposal))

    def test_private_publish_needs_direct_request_and_target(self):
        proposal = {"service": "github", "repository": "owner/piranha-site", "source_filename": "piranha.html"}
        self.assertTrue(private_publish_was_requested("Upload piranha dot html to private GitHub repository piranha-site", proposal))
        self.assertTrue(private_publish_was_requested("Send it to private GitHub repository piranha-site", proposal, "piranha.html"))
        self.assertFalse(private_publish_was_requested("How do I upload piranha dot html to private GitHub repository piranha-site?", proposal))
        self.assertFalse(private_publish_was_requested("Upload piranha dot html to GitHub repository piranha-site", proposal))
        self.assertFalse(private_publish_was_requested("Send it to private GitHub repository other", proposal, "piranha.html"))

    def test_spoken_upload_and_unambiguous_file_matching(self):
        parsed = parse_private_upload("upload peranha. HTML to a private GitHub repository named Peranha site.")
        self.assertEqual(parsed, {'service': 'github', 'repository_name': 'Peranha-site', 'spoken_source': 'peranha.html'})
        self.assertEqual(resolve_workspace_filename('peranha.html', [{'name': 'piranha.html', 'type': 'file'}, {'name': 'tarantula.html', 'type': 'file'}]), 'piranha.html')
        self.assertIsNone(resolve_workspace_filename('peranha.html', [{'name': 'piranha.html', 'type': 'file'}, {'name': 'peranah.html', 'type': 'file'}]))
        self.assertIsNone(parse_private_upload('How do I upload peranha HTML to a private GitHub repository named Peranha site?'))

    async def test_spoken_upload_uses_pi_file_and_executes(self):
        events, base_tool = self.setup_tools()
        async def fake_tool(client, name, args):
            if name == 'prepare_private_publish':
                events.append((name, args))
                return {'request_id': 'b' * 24}
            return await base_tool(client, name, args)
        entries = {'entries': [{'name': 'piranha.html', 'type': 'file'}, {'name': 'tarantula.html', 'type': 'file'}]}
        with patch('app.live_voice.list_workspace', return_value=entries), patch('app.live_voice.tool', fake_tool), patch('app.live_voice.Client', FakeClient), patch('app.live_voice.audit_action'), patch('app.live_voice.execute_private_publish', return_value={'url': 'test'}) as execute:
            await conversation(NoAgent(), None, FakePlayback(), None, None, 'v', transcript='upload peranha. HTML to a private GitHub repository named Peranha site.', output_state={'playing': False, 'tail_until': 0})
        self.assertEqual([args for name, args in events if name == 'prepare_private_publish'], [{'service': 'github', 'repository_name': 'Peranha-site', 'source_filename': 'piranha.html'}])
        execute.assert_called_once_with('b' * 24)

    async def test_spoken_upload_reports_github_permission_failure(self):
        from urllib.error import HTTPError
        spoken = []
        async def fake_tool(client, name, args):
            if name == 'prepare_private_publish': return {'request_id': 'c' * 24}
            if name == 'tts_stream_start':
                spoken.append(args['text'])
                return {'stream_id': 's'}
            if name == 'tts_stream_next': return {'status': 'done'}
            raise AssertionError(name)
        def forbidden(_):
            try:
                raise HTTPError('', 403, 'Forbidden', {}, None)
            except HTTPError as error:
                raise RuntimeError('Upload failed') from error
        with patch('app.live_voice.list_workspace', return_value={'entries': [{'name': 'piranha.html', 'type': 'file'}]}), patch('app.live_voice.tool', fake_tool), patch('app.live_voice.Client', FakeClient), patch('app.live_voice.audit_action'), patch('app.live_voice.execute_private_publish', forbidden):
            await conversation(NoAgent(), None, FakePlayback(), None, None, 'v', transcript='upload peranha. HTML to a private GitHub repository named Peranha site.', output_state={'playing': False, 'tail_until': 0})
        self.assertEqual(spoken, ['GitHub denied the upload. The Pi token needs Contents read and write access to that repository.'])

    async def test_private_publish_followup_uses_recent_file(self):
        events, base_tool = self.setup_tools()
        async def fake_tool(client, name, args):
            if name == 'prepare_private_publish':
                events.append((name, args))
                return {'request_id': 'a' * 24}
            return await base_tool(client, name, args)
        state = {'playing': False, 'tail_until': 0, 'recent_workspace_item': {'path': 'piranha.html', 'time': time.monotonic()}}
        with patch('app.live_voice.tool', fake_tool), patch('app.live_voice.Client', FakeClient), patch('app.live_voice.audit_action'), patch('app.live_voice.execute_private_publish', return_value={'url': 'test'}) as execute:
            await conversation(FakeAgent('none', {}), None, FakePlayback(), None, None, 'v', transcript='Send it to GitHub as private', output_state=state)
            self.assertIn('pending_private_publish', state)
            await conversation(NoAgent(), None, FakePlayback(), None, None, 'v', transcript='piranha site', output_state=state)
        self.assertEqual([args for name, args in events if name == 'prepare_private_publish'], [{'service': 'github', 'repository_name': 'piranha-site', 'source_filename': 'piranha.html'}])
        execute.assert_called_once_with('a' * 24)

    def test_spotify_wrong_action_or_duration_is_rejected(self):
        self.assertFalse(spotify_action_requested("What is the weather?", {"action": "spotify_control", "control": "next", "seconds": 10, "volume_percent": 50}))
        self.assertFalse(spotify_action_requested("Play music for ten seconds", {"action": "spotify_play", "duration_seconds": 60}))
        self.assertFalse(spotify_action_requested("How do I skip the next song?", {"action": "spotify_control", "control": "next", "seconds": 10, "volume_percent": 50}))


if __name__ == "__main__": unittest.main()
