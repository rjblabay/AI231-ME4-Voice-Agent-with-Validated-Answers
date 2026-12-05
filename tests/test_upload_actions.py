import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.mcp.upload_actions import prepare_upload, execute_requested_upload
from app.mcp.private_publish import prepare_private_publish, execute_private_publish


class UploadTests(unittest.TestCase):
    def test_prepare_supports_binary_and_nested_workspace_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / 'data'
            (data / 'assets').mkdir(parents=True)
            raw = bytes(range(256)) * 200
            (data / 'assets' / 'sample.bin').write_bytes(raw)
            with patch.dict(os.environ, {'HOME': tmp, 'ME3_AGENT_DATA': str(data), 'ME3_FILE_WORKSPACE': str(data)}):
                result = prepare_upload('github', 'owner/repo', 'assets/sample.bin', 'assets/sample.bin')
                staged = Path(tmp) / '.config/full-duplex-agent/pending-uploads' / (result['request_id'] + '.json')
                import base64
                self.assertEqual(base64.b64decode(json.loads(staged.read_text())['content_base64']), raw)

    def test_binary_upload_preserves_original_bytes(self):
        from io import BytesIO
        import base64
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / 'data'
            data.mkdir()
            raw = b'\x00\xffbinary-data'
            (data / 'photo.png').write_bytes(raw)
            response = BytesIO(b'{"content":{"html_url":"https://github.example/file"}}')
            with patch.dict(os.environ, {'HOME': tmp, 'ME3_AGENT_DATA': str(data), 'ME3_FILE_WORKSPACE': str(data), 'GITHUB_TOKEN': 'fake'}), patch('app.mcp.upload_actions.urlopen', return_value=response) as network:
                result = prepare_upload('github', 'owner/repo', 'photo.png', 'photo.png')
                self.assertEqual(execute_requested_upload(result['request_id'])['status'], 'uploaded')
                self.assertEqual(base64.b64decode(json.loads(network.call_args.args[0].data)['content']), raw)

    def test_nested_source_cannot_follow_a_symbolic_link(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as external:
            data = Path(tmp) / 'data'
            data.mkdir()
            (Path(external) / 'outside.bin').write_bytes(b'x')
            (data / 'outside').symlink_to(external, target_is_directory=True)
            with patch.dict(os.environ, {'HOME': tmp, 'ME3_AGENT_DATA': str(data), 'ME3_FILE_WORKSPACE': str(data)}):
                with self.assertRaises((ValueError, OSError)):
                    prepare_upload('github', 'owner/repo', 'outside/outside.bin', 'outside.bin')
    def test_private_huggingface_dataset_is_verified_before_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "a.txt").write_text("hello")
            client = unittest.mock.MagicMock()
            client.whoami.return_value = {"name": "owner"}
            client.dataset_info.return_value = SimpleNamespace(private=True)
            with patch.dict(os.environ, {"HOME": tmp, "ME3_AGENT_DATA": str(data), "HF_TOKEN": "fake"}), patch("huggingface_hub.HfApi", return_value=client), patch("app.mcp.private_publish._execute_upload", return_value={"status": "uploaded", "url": "example"}) as upload:
                prepared = prepare_private_publish("huggingface_dataset", "my-data", "a.txt")
                self.assertTrue(execute_private_publish(prepared["request_id"])["private"])
                upload.assert_called_once()

    def test_private_publish_creates_private_repository_and_uploads(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "piranha.html").write_text("hello")
            with patch.dict(os.environ, {"HOME": tmp, "ME3_AGENT_DATA": str(data)}), patch("app.mcp.private_publish._github") as github, patch("app.mcp.private_publish._execute_upload", return_value={"status": "uploaded", "url": "example"}):
                from urllib.error import HTTPError
                github.side_effect = [{"login": "owner"}, HTTPError("", 404, "", {}, None), {"private": True, "full_name": "owner/site"}]
                prepared = prepare_private_publish("github", "site", "piranha.html")
                result = execute_private_publish(prepared["request_id"])
                self.assertTrue(result["private"])
                self.assertEqual(github.call_args.kwargs["body"]["private"], True)
                with self.assertRaises(FileNotFoundError):
                    execute_private_publish(prepared["request_id"])

    def test_private_publish_rejects_existing_public_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "a.txt").write_text("hello")
            with patch.dict(os.environ, {"HOME": tmp, "ME3_AGENT_DATA": str(data)}), patch("app.mcp.private_publish._github", side_effect=[{"login": "owner"}, {"private": False, "full_name": "owner/site"}]), patch("app.mcp.private_publish._execute_upload") as upload:
                prepared = prepare_private_publish("github", "site", "a.txt")
                with self.assertRaises(ValueError): execute_private_publish(prepared["request_id"])
                upload.assert_not_called()
    def test_prepare_stages_exact_snapshot_without_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "report.txt").write_text("hello\n", encoding="utf-8")
            with patch.dict(os.environ, {"HOME": tmp, "ME3_AGENT_DATA": str(data)}):
                result = prepare_upload("github", "owner/repo", "report.txt", "notes/report.txt")
                staged = Path(tmp) / ".config/full-duplex-agent/pending-uploads" / (result["request_id"] + ".json")
                payload = json.loads(staged.read_text())
                self.assertEqual(payload["content"], "hello\n")
                self.assertEqual(staged.stat().st_mode & 0o777, 0o600)
                self.assertEqual(result["status"], "awaiting_terminal_approval")

    def test_traversal_and_hidden_destinations_rejected(self):
        with self.assertRaises(ValueError):
            prepare_upload("github", "owner/repo", "hello.txt", "../secrets")
        with self.assertRaises(ValueError):
            prepare_upload("github", "owner/repo", "hello.txt", ".github/workflows/test.yml")

    def test_attempt_is_claimed_once_even_if_network_result_is_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            (data / "report.txt").write_text("hello\n", encoding="utf-8")
            with patch.dict(os.environ, {"HOME": tmp, "ME3_AGENT_DATA": str(data), "GITHUB_TOKEN": "fake"}), patch("app.mcp.upload_actions.urlopen", side_effect=TimeoutError("uncertain")) as network:
                request_id = prepare_upload("github", "owner/repo", "report.txt", "notes/report.txt")["request_id"]
                with self.assertRaises(TimeoutError):
                    execute_requested_upload(request_id)
                with self.assertRaises(FileNotFoundError):
                    execute_requested_upload(request_id)
                self.assertEqual(network.call_count, 1)
