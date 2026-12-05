import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.dashboard.server import app
from app.import_pipeline import Imports, Limits


class ImportAPITests(unittest.TestCase):
    def test_dashboard_resume_and_request_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Imports(Path(directory), Limits(reserve_bytes=0))
            with patch('app.dashboard.import_routes.Imports', return_value=store):
                client = TestClient(app, base_url='http://127.0.0.1:8780')
                payload = {'name': 'note.txt', 'size': 8, 'sha256': hashlib.sha256(b'abcdefgh').hexdigest()}
                self.assertEqual(client.post('/api/imports', json=payload).status_code, 403)
                headers = {'x-me3-dashboard': '1'}
                item = client.post('/api/imports', json=payload, headers=headers).json()
                url = '/api/imports/' + item['id']
                response = client.put(url+'/chunks?offset=0', content=b'abcd', headers=headers)
                self.assertEqual(response.json()['received'], 4)
                self.assertEqual(client.post('/api/imports', json=payload, headers=headers).json()['received'], 4)
                self.assertEqual(client.put(url+'/chunks?offset=0', content=b'xxxx', headers=headers).status_code, 409)
                self.assertEqual(client.post(url+'/complete', headers=headers).status_code, 409)
                self.assertEqual(client.put(url+'/chunks?offset=4', content=b'efgh', headers=headers).json()['received'], 8)
                self.assertEqual(client.get('/api/imports').json()['imports'][0]['received'], 8)
                self.assertEqual(client.post('/api/imports', json={**payload, 'name':'../bad'}, headers=headers).status_code, 400)
                self.assertEqual(client.get('/imports').status_code, 200)
