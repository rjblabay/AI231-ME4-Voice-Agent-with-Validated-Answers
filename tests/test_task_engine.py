import multiprocessing
from pathlib import Path
import tempfile
import time
import unittest

from app.task_engine import Tasks, Retryable, run_one, serve, task_notice


def crash_handler(ctx, data):
    root = ctx.tasks.path.parent
    def stage():
        with (root / 'calls').open('a') as stream:
            stream.write('once\n')
        return 42
    result = ctx.step('first', stage)
    (root / 'ready').touch()
    while not (root / 'release').exists():
        time.sleep(0.01)
    return result


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.tasks = Tasks(Path(self.directory.name) / 'tasks.sqlite3')
        self.job = self.tasks.create('example', 'An offline job', {})['task_id']

    def test_result_survives_restart_and_acknowledgement(self):
        run_one(self.tasks, {'example': lambda ctx, data: ctx.step('calculate', lambda: 42)})
        reopened = Tasks(self.tasks.path)
        self.assertEqual(reopened.get(self.job)['result'], 42)
        self.assertEqual(len(reopened.inbox()), 1)
        self.assertEqual(reopened.inbox(acknowledge=self.job), [])
        self.assertEqual(reopened.get(self.job)['result'], 42)

    def test_fresh_voice_session_skips_old_results_without_losing_them(self):
        run_one(self.tasks, {'example': lambda ctx, data: 42})
        new_job = self.tasks.create('example', 'Another job', {})['task_id']
        started = time.time()
        self.assertEqual(self.tasks.inbox(completed_since=started), [])
        self.assertEqual(len(self.tasks.inbox()), 1)
        self.assertEqual(self.tasks.get(self.job)['result'], 42)
        # A job accepted before startup but completed afterward still announces.
        run_one(self.tasks, {'example': lambda ctx, data: 43})
        self.assertEqual([j['task_id'] for j in self.tasks.inbox(completed_since=started)], [new_job])

    def test_import_notice_is_plain_language(self):
        notice = task_notice({'kind': 'github_import', 'objective': 'Import owner/repo',
                              'state': 'completed', 'payload': {'repository': 'owner/repo'},
                              'result': {'repository': 'owner/repo', 'files': 3,
                                         'searchable_files': 1, 'commit': 'secret-commit'}})
        self.assertIn('3 files downloaded', notice)
        self.assertIn('1 searchable', notice)
        self.assertNotIn('{', notice)
        self.assertNotIn('secret-commit', notice)

    def test_pause_finishes_current_stage_and_resume_skips_it(self):
        calls = []
        def handler(ctx, data):
            def stage():
                calls.append(1)
                self.tasks.control(self.job, 'pause')
                return 'saved'
            ctx.step('first', stage)
            return ctx.step('second', lambda: 'finished')
        run_one(self.tasks, {'example': handler})
        self.assertEqual(self.tasks.get(self.job)['state'], 'paused')
        self.assertEqual(self.tasks.get(self.job)['checkpoints'], {'first': 'saved'})
        self.tasks.control(self.job, 'resume')
        run_one(self.tasks, {'example': handler})
        self.assertEqual(calls, [1])
        self.assertEqual(self.tasks.get(self.job)['result'], 'finished')

    def test_cancel_during_stage_never_becomes_completed(self):
        def handler(ctx, data):
            self.tasks.control(self.job, 'cancel')
            return 'should not be delivered'
        run_one(self.tasks, {'example': handler})
        self.assertEqual(self.tasks.get(self.job)['state'], 'cancelled')
        self.assertEqual(self.tasks.inbox(), [])

    def test_transient_retry_is_bounded_and_error_is_sanitized(self):
        def handler(ctx, data):
            raise Retryable('SECRET')
        for _ in range(4):
            with self.tasks.db() as db:
                db.execute('UPDATE tasks SET ready=0')
            run_one(self.tasks, {'example': handler})
        item = self.tasks.get(self.job)
        self.assertEqual(item['state'], 'failed')
        self.assertEqual(item['attempts'], 4)
        self.assertNotIn('SECRET', item['error'])

    def test_permanent_error_does_not_retry(self):
        def handler(ctx, data):
            raise ValueError('bad input')
        run_one(self.tasks, {'example': handler})
        self.assertEqual(self.tasks.get(self.job)['state'], 'failed')

    def test_worker_kill_recovery_preserves_checkpoint(self):
        context = multiprocessing.get_context('spawn')
        saved = Path(self.directory.name) / 'ready'
        release = Path(self.directory.name) / 'release'
        marker = Path(self.directory.name) / 'calls'
        worker = context.Process(target=serve, args=(self.tasks, {'example': crash_handler}))
        worker.start()
        try:
            self.assertTrue(wait_for(saved.exists))
            # Foreground status remains available while the worker is occupied.
            self.assertEqual(self.tasks.get(self.job)['state'], 'running')
        finally:
            worker.kill()
            worker.join(5)
        release.touch()
        saved.unlink()
        worker = context.Process(target=serve, args=(self.tasks, {'example': crash_handler}))
        worker.start()
        try:
            self.assertTrue(wait_for(lambda: self.tasks.get(self.job)['state'] == 'completed'))
        finally:
            worker.terminate()
            worker.join(5)
        self.assertEqual(marker.read_text(), 'once\n')
        self.assertEqual(self.tasks.get(self.job)['checkpoints']['first'], 42)

    def test_unknown_task_and_invalid_control(self):
        with self.assertRaises(ValueError):
            self.tasks.get('missing')
        with self.assertRaises(ValueError):
            self.tasks.control(self.job, 'execute_shell')
