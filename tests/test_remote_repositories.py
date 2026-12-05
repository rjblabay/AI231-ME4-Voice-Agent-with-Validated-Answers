import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import remote_repositories as remote
from app.task_engine import Tasks, run_one


class RemoteRepositoryTests(unittest.TestCase):
    def proposal(self, operation='publish', service='github', **parameters):
        return {'service': service, 'operation': operation, 'repository': 'owner/deep-learning-weekly',
                'parameters': parameters}

    def test_public_publish_is_authorized_without_destination_path_question(self):
        p = self.proposal(private=False)
        self.assertTrue(remote.change_requested('Create a public GitHub repo called deep learning weekly', p))
        self.assertFalse(remote.change_requested('Create a private GitHub repo called deep learning weekly', p))

    def test_wrong_repo_service_and_negation_are_rejected(self):
        p = self.proposal(private=False)
        for text in ('Never create public deep learning weekly',
                     'Create public Hugging Face deep learning weekly',
                     'Create public another repo'):
            self.assertFalse(remote.change_requested(text, p), text)
        self.assertFalse(remote.change_requested('Create public deep learning weeklyish', p))

    def test_destructive_file_and_branch_require_exact_target(self):
        p = self.proposal('delete_file', path='notes.md')
        self.assertFalse(remote.change_requested('Delete README.md from deep learning weekly', p))
        self.assertTrue(remote.change_requested('Delete notes.md from deep learning weekly', p))
        self.assertFalse(remote.change_requested('Delete notes.md.bak from deep learning weekly', p))
        self.assertFalse(remote.change_requested("Don't delete notes.md from deep learning weekly", p))
        self.assertFalse(remote.change_requested('Delete notes.md from other/deep-learning-weekly', p))
        self.assertFalse(remote.change_requested('Delete notes.md from deep learning weekly',
                                                 self.proposal('delete_repository')))
        self.assertTrue(remote.change_requested('Delete repository owner/deep-learning-weekly',
                                                self.proposal('delete_repository')))
        self.assertFalse(remote.change_requested('Create a public repo deep learning weekly',
                                                 self.proposal('visibility', private=False)))
        self.assertTrue(remote.change_requested('Make deep learning weekly public',
                                                self.proposal('visibility', private=False)))

    def test_validation_rejects_traversal_bad_parameters_and_unversioned_updates(self):
        for path in ('../secret', '/tmp/file', '.git/config', 'a//b'):
            with self.assertRaises(ValueError):
                remote.validate_change('github', 'publish', 'owner/repo', {'path': path})
        for operation in ('write_file', 'delete_file', 'merge'):
            with self.assertRaises(ValueError):
                remote.validate_change('github', operation, 'owner/repo', {})
        with self.assertRaises(ValueError):
            remote.validate_change('github', 'publish', 'owner/repo', {'arbitrary_shell': 'bad'})

    def test_defaults_and_utf8_payload(self):
        payload = remote.validate_change('huggingface', 'publish', 'owner/repo', {'content': 'Hello π'})
        self.assertEqual(payload['parameters']['path'], 'README.md')
        self.assertEqual(base64.b64decode(payload['parameters']['content_base64']).decode(), 'Hello π')

    def test_multi_file_push_requires_revision_and_unique_paths(self):
        files = [{'path': 'one.txt', 'content': 'one'}, {'path': 'two.txt', 'content': 'two'}]
        with self.assertRaises(ValueError):
            remote.validate_change('github', 'push', 'owner/repo', {'files': files})
        payload = remote.validate_change('github', 'push', 'owner/repo',
                                         {'files': files, 'expected_revision': 'abc123'})
        self.assertEqual(len(payload['parameters']['files']), 2)
        with self.assertRaises(ValueError):
            remote.validate_change('github', 'push', 'owner/repo',
                                   {'files': files + files, 'expected_revision': 'abc123'})

    def test_task_status_does_not_send_upload_payload_back_to_model(self):
        with tempfile.TemporaryDirectory() as directory:
            tasks = Tasks(Path(directory) / 'jobs.sqlite3')
            payload = remote.validate_change('github', 'push', 'owner/repo',
                    {'files': [{'path': 'one.txt', 'content': 'PRIVATE DATA'}], 'expected_revision': 'abc123'})
            job = tasks.create('repository_change', 'Push', payload)
            self.assertNotIn('content_base64', job['payload']['parameters']['files'][0])
            with tasks.db() as db:
                raw = db.execute('SELECT payload FROM tasks').fetchone()[0]
            self.assertIn('content_base64', raw)

    def test_hf_merge_opens_draft_as_part_of_requested_merge(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        api = Mock()
        api.repo_info.return_value = SimpleNamespace(sha='abc123')
        api.get_discussion_details.side_effect = [SimpleNamespace(status='draft'),
                                                  SimpleNamespace(status='merged', url='https://example.test/pr/1')]
        with patch.object(remote, 'hf', return_value=api):
            result = remote.hf_change('merge', 'owner/repo', {'expected_revision': 'abc123', 'number': 1})
        api.change_discussion_status.assert_called_once_with(repo_id='owner/repo', repo_type='model',
                                                             discussion_num=1, new_status='open')
        self.assertTrue(result['merged'])

    def test_create_respects_public_and_verifies_remote_state(self):
        calls = []
        def api(path, method='GET', body=None):
            calls.append((path, method, body))
            if path == '/user': return {'login': 'owner'}
            if path == '/user/repos': return {}
            if len([x for x in calls if x[0] == '/repos/owner/repo']) == 1:
                raise remote.RemoteError(404)
            return {'private': False, 'html_url': 'https://github.com/owner/repo'}
        with patch.object(remote, 'github', api):
            result = remote.github_change('create', 'owner/repo', {'private': False})
        self.assertEqual(result['status'], 'verified')
        self.assertIn(('/user/repos', 'POST', {'name': 'repo', 'private': False, 'auto_init': False}), calls)

    def test_existing_private_repo_is_not_silently_made_public(self):
        with patch.object(remote, 'github', return_value={'private': True}):
            with self.assertRaises(ValueError):
                remote.github_change('create', 'owner/repo', {'private': False})

    def test_interrupted_write_is_not_automatically_repeated(self):
        with tempfile.TemporaryDirectory() as directory:
            tasks = Tasks(Path(directory) / 'jobs.sqlite3')
            job = tasks.create('repository_change', 'Write', {})['task_id']
            with tasks.db() as db:
                db.execute('UPDATE tasks SET checkpoints=? WHERE id=?',
                           ('{"write_attempt_started": 1}', job))
            with patch.object(remote, 'execute_change') as execute:
                run_one(tasks, {'repository_change': remote.repository_job})
                execute.assert_not_called()
            self.assertEqual(tasks.get(job)['state'], 'failed')

    def test_proposal_acceptance_is_idempotent_and_bound_to_stored_payload(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(remote, 'ROOT', Path(directory)), \
                patch.object(remote, 'github', return_value={'login': 'owner'}):
            p = remote.prepare_repository_change('github', 'create', 'owner/demo', {'private': False})
            request = 'Create public GitHub repository owner/demo'
            first = remote.accept_repository_change(p, request)
            second = remote.accept_repository_change(p, request)
            self.assertEqual(first['task_id'], second['task_id'])
            with self.assertRaises(ValueError):
                remote.accept_repository_change(p, 'Create public owner/another')

    def test_hf_public_create_uses_repository_type(self):
        from types import SimpleNamespace
        from huggingface_hub.errors import RepositoryNotFoundError
        from unittest.mock import Mock
        import httpx
        for kind in ('model', 'dataset', 'space'):
            with self.subTest(kind=kind):
                api = Mock()
                api.repo_info.side_effect = [RepositoryNotFoundError('missing', response=httpx.Response(
                    404, request=httpx.Request('GET', 'https://huggingface.co/api/models/owner/demo'))),
                    SimpleNamespace(private=False)]
                with patch.object(remote, 'hf', return_value=api):
                    result = remote.hf_change('create', 'owner/demo', {'private': False, 'repo_type': kind})
                extra = {'space_sdk': 'static'} if kind == 'space' else {}
                api.create_repo.assert_called_once_with(repo_id='owner/demo', repo_type=kind, private=False, **extra)
                self.assertEqual(result['status'], 'verified')
