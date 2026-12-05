import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.dashboard import server


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app, base_url='http://127.0.0.1:8780')

    def test_state_and_host_restriction(self):
        self.assertEqual(self.client.get('/api/state').status_code, 200)
        self.assertEqual(self.client.get('/api/state', headers={'host': 'evil.example'}).status_code, 403)
        self.assertEqual(self.client.get('/api/state', headers={'origin': 'https://evil.example'}).status_code, 403)

    def test_event_validation_and_bounded_messages(self):
        server.messages.clear()
        events = server.Events()
        events.datagram_received(json.dumps({'type': 'user', 'text': 'hello', 'pid': 123}).encode(), ('127.0.0.1', 1))
        events.datagram_received(json.dumps({'type': 'user', 'text': 'forged', 'pid': 123}).encode(), ('192.0.2.1', 1))
        self.assertEqual([item['text'] for item in server.messages], ['hello'])
        server.messages.clear()

    def test_spotify_requires_dashboard_header_and_known_action(self):
        self.assertEqual(self.client.post('/api/spotify', json={'action': 'play'}).status_code, 403)
        self.assertEqual(self.client.post('/api/spotify', json={'action': 'delete'}, headers={'x-me3-dashboard': '1'}).status_code, 400)

    def test_spotify_controls_forward_to_service(self):
        async def fake_call(url, name, args=None):
            if name == 'spotify_control':
                self.assertEqual(args, {'action': 'next'})
                return {'status': 'ok'}
            return {'playing': True, 'track': 'Example', 'artists': []}
        with patch('app.dashboard.server.call', fake_call):
            result = self.client.post('/api/spotify', json={'action': 'next'}, headers={'x-me3-dashboard': '1'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {'status': 'ok'})

    def test_html_preview_is_confined_and_sandboxed(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'ME3_FILE_WORKSPACE': folder}):
            (Path(folder) / 'site.html').write_text('<h1>Hello</h1><script>alert(1)</script>')
            (Path(folder) / 'link.html').symlink_to('/etc/passwd')
            result = self.client.get('/preview/site.html')
            self.assertEqual(result.status_code, 200)
            self.assertIn('sandbox', result.headers['content-security-policy'])
            self.assertIn("default-src 'none'", result.headers['content-security-policy'])
            self.assertEqual(self.client.get('/preview/link.html').status_code, 404)
            self.assertEqual(self.client.get('/preview/secret.txt').status_code, 404)


if __name__ == '__main__': unittest.main()
