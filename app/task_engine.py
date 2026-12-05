"""Durable, serial task execution. Only registered Python handlers may run."""
from __future__ import annotations

import argparse
import fcntl
import json
from pathlib import Path
import sqlite3
import time
import uuid


class Stopped(Exception):
    pass


class Retryable(Exception):
    """A handler explicitly classified a transient failure."""


class TaskFailure(Exception):
    MESSAGES = {
        'credentials': 'Required service credentials are missing or invalid.',
        'permissions': 'The service denied this action; check token permissions and repository access.',
        'uncertain': 'A remote write was interrupted. Check remote state before retrying; it was not repeated.',
        'conflict': 'The remote target changed or conflicts with the request. Read its current state before retrying.',
        'verification': 'The deliverable did not pass its completion checks; completed work is preserved.',
        'research': 'No usable research evidence was obtained. Saved search failures are available in task status.',
        'budget': 'The execution budget was reached. Saved steps are preserved.',
        'import': 'Import verification or extraction failed. See the import status for the recorded reason.',
    }

    def __init__(self, code):
        self.code = code
        super().__init__(self.MESSAGES[code])


class Tasks:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, kind TEXT, objective TEXT, payload TEXT,
                state TEXT, checkpoints TEXT DEFAULT '{}', result TEXT,
                error TEXT, attempts INTEGER DEFAULT 0, ready REAL DEFAULT 0,
                notified INTEGER DEFAULT 0, created REAL, updated REAL)''')
            columns = {row[1] for row in db.execute('PRAGMA table_info(tasks)')}
            if 'stage' not in columns:
                db.execute('ALTER TABLE tasks ADD COLUMN stage TEXT')
            if 'contract' not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN contract TEXT DEFAULT '{}'")
            db.execute('CREATE TABLE IF NOT EXISTS task_events (task_id TEXT, stage TEXT, '
                       'state TEXT, detail TEXT, created REAL)')
            db.execute('CREATE TABLE IF NOT EXISTS task_bindings (session_id TEXT PRIMARY KEY, task_id TEXT)')
        self.path.chmod(0o600)

    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def create(self, kind, objective, payload, task_id=None, *, contract=None):
        task_id = task_id or uuid.uuid4().hex
        now = time.time()
        contract = contract or {'version': 1, 'goal': objective,
                                'scope': {'kind': kind, 'repository': payload.get('repository')},
                                'limits': {'max_steps': 40, 'max_attempts': 4},
                                'done_when': ['handler result verified'], 'authorization': 'typed accepted task'}
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO tasks '
                       '(id,kind,objective,payload,state,created,updated,contract) VALUES (?,?,?,?,?,?,?,?)',
                       (task_id, kind, objective, json.dumps(payload), 'queued', now, now, json.dumps(contract)))
        return self.get(task_id)

    def get(self, task_id):
        with self.db() as db:
            row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown task ID')
        item = dict(row)
        item['task_id'] = item.pop('id')
        for key in ('payload', 'checkpoints', 'result', 'contract'):
            item[key] = json.loads(item[key]) if item[key] else None
        if item['kind'] == 'repository_change':
            parameters = item['payload'].get('parameters', {})
            encoded = parameters.pop('content_base64', None)
            if encoded is not None:
                parameters['upload_encoded_bytes'] = len(encoded)
            for entry in parameters.get('files', []):
                encoded = entry.pop('content_base64', None)
                if encoded is not None:
                    entry['upload_encoded_bytes'] = len(encoded)
        return item

    def event(self, task_id, stage, state, detail=''):
        with self.db() as db:
            db.execute('INSERT INTO task_events VALUES (?,?,?,?,?)',
                       (task_id, stage, state, detail, time.time()))

    def events(self, task_id):
        self.get(task_id)
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT stage,state,detail,created FROM task_events '
                                                'WHERE task_id=? ORDER BY rowid', (task_id,))]

    def bind(self, session_id, task_id):
        self.get(task_id)
        with self.db() as db:
            db.execute('INSERT INTO task_bindings VALUES (?,?) ON CONFLICT(session_id) '
                       'DO UPDATE SET task_id=excluded.task_id', (session_id, task_id))

    def current(self, session_id):
        with self.db() as db:
            row = db.execute('SELECT task_id FROM task_bindings WHERE session_id=?', (session_id,)).fetchone()
        return self.get(row[0]) if row else None

    def list(self):
        with self.db() as db:
            ids = [r[0] for r in db.execute('SELECT id FROM tasks ORDER BY created DESC LIMIT 100')]
        return [self.get(i) for i in ids]

    def control(self, task_id, action):
        allowed = {'pause': ('queued', 'running', 'waiting_retry'),
                   'resume': ('paused', 'failed', 'partial'),
                   'cancel': ('queued', 'running', 'waiting_retry', 'paused', 'failed', 'partial')}
        if action not in allowed:
            raise ValueError('Use pause, resume, or cancel')
        state = {'pause': 'paused', 'resume': 'queued', 'cancel': 'cancelled'}[action]
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT kind,state,checkpoints FROM tasks WHERE id=?', (task_id,)).fetchone()
            if row and action == 'resume' and row['kind'] == 'research_report' and row['state'] in ('failed', 'partial'):
                saved = json.loads(row['checkpoints'])
                downstream = {'draft', 'verify_citations', 'save_report', 'verify_report', 'publish_and_verify',
                              'verify_delivery', 'coverage'}
                retained = {key: value for key, value in saved.items() if key not in downstream
                            and not (key.startswith('search_') and value.get('error'))
                            and not (key.startswith('source_') and (not value or value.get('coverage') != 'page text'))}
                db.execute('UPDATE tasks SET checkpoints=? WHERE id=?', (json.dumps(retained), task_id))
            db.execute('UPDATE tasks SET state=?, updated=?, ready=0, error=NULL, '
                       'notified=CASE WHEN ?="resume" THEN 0 ELSE notified END, '
                       'attempts=CASE WHEN ?="resume" THEN 0 ELSE attempts END '
                       f'WHERE id=? AND state IN ({",".join("?" for _ in allowed[action])})',
                       (state, time.time(), action, action, task_id, *allowed[action]))
        self.event(task_id, 'control', self.get(task_id)['state'], action)
        return self.get(task_id)

    def inbox(self, acknowledge=None, *, completed_since=None,session_id=None):
        with self.db() as db:
            if acknowledge:
                db.execute('UPDATE tasks SET notified=1 WHERE id=? AND state IN ("completed","failed","partial")',
                           (acknowledge,))
            query = ('SELECT id FROM tasks WHERE notified=0 '
                     'AND state IN ("completed","failed","partial")')
            parameters = ()
            if completed_since is not None:
                query += ' AND updated>=?'
                parameters = (completed_since,)
            if session_id is not None:
                query += " AND COALESCE(json_extract(contract,'$.session_id'),'voice')=?"
                parameters += (session_id,)
            ids = [r[0] for r in db.execute(query + ' ORDER BY created', parameters)]
        return [self.get(i) for i in ids]


def task_notice(job):
    """Speak a concise result; full identifiers and metadata stay in task status."""
    label = job['objective']
    if job['kind'] in {'dataset_publish','repository_change'} and job['state']=='completed':
        result=job.get('result') or {}
        return ('Upload verified: '+result['url']+'.') if result.get('status')=='verified' and result.get('url') else 'The repository task has no verified destination.'
    if job['kind']=='analysis' and job['state'] in ('completed','partial'):
        result=job.get('result') or {}
        from app.analysis_speech import summarize_result
        return ('Analysis finished with some unresolved parts. ' if job['state']=='partial' else 'Analysis complete. ')+summarize_result(result)
    if job['kind'] == 'document_extract' and job['state'] in ('completed', 'partial'):
        return ('Document extraction and OCR finished' + (' with coverage gaps.' if job['state']=='partial' else '.')
                + ' Indexing has not run yet.')
    if job['state'] == 'failed':
        return f"Task failed: {label}. Ask me for the task status for details."
    if job['state'] == 'partial':
        return 'A partial research report is ready. It includes coverage limits; ask for the result or status.'
    if job['kind'] == 'file_import':
        return 'The file is verified and archive preparation is complete. Indexing has not run yet.'
    result = job.get('result') or {}
    if job['kind'] == 'github_import' and isinstance(result, dict):
        return (f"The import of {result.get('repository', job['payload']['repository'])} finished. "
                f"{result.get('files', 0)} files downloaded; "
                f"{result.get('searchable_files', 0)} searchable. "
                "Only Markdown, plain text, and reStructuredText files are searchable so far.")
    return f"Task completed: {label}. The result is ready."


class Context:
    def __init__(self, tasks, task_id):
        self.tasks, self.task_id = tasks, task_id

    def check(self):
        if self.tasks.get(self.task_id)['state'] != 'running':
            raise Stopped()

    def step(self, name, operation):
        self.check()
        saved = self.tasks.get(self.task_id)['checkpoints']
        if name in saved:
            return saved[name]
        limit = self.tasks.get(self.task_id)['contract'].get('limits', {}).get('max_steps', 40)
        if len(saved) >= limit:
            raise TaskFailure('budget')
        with self.tasks.db() as db:
            db.execute('UPDATE tasks SET stage=?,updated=? WHERE id=?',
                       (name, time.time(), self.task_id))
        self.tasks.event(self.task_id, name, 'started')
        try:
            value = operation()
        except Exception as exc:
            code = getattr(exc, 'code', None) or getattr(getattr(exc, 'response', None), 'status_code', None)
            detail = type(exc).__name__ + (f' HTTP {code}' if type(code) is int else '')
            self.tasks.event(self.task_id, name, 'failed', detail)
            raise
        # Save successful work even when pause/cancel arrived during this operation.
        with self.tasks.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT checkpoints FROM tasks WHERE id=?', (self.task_id,)).fetchone()
            saved = json.loads(row[0])
            saved[name] = value
            db.execute('UPDATE tasks SET checkpoints=?,updated=? WHERE id=?',
                       (json.dumps(saved), time.time(), self.task_id))
        self.tasks.event(self.task_id, name, 'saved')
        self.check()
        return value


def run_one(tasks, handlers):
    with tasks.db() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT id,kind,payload FROM tasks WHERE state IN ("queued","waiting_retry") '
                         'AND ready<=? ORDER BY created LIMIT 1', (time.time(),)).fetchone()
        if row is None:
            return False
        db.execute('UPDATE tasks SET state="running", attempts=attempts+1,updated=? WHERE id=?',
                   (time.time(), row['id']))
    task_id = row['id']
    tasks.event(task_id, 'execution', 'started')
    try:
        result = handlers[row['kind']](Context(tasks, task_id), json.loads(row['payload']))
        Context(tasks, task_id).check()
        if row['kind'] in ('repository_change', 'file_import','dataset_publish') and (not isinstance(result, dict) or result.get('status') != 'verified'):
            raise TaskFailure('verification')
        if row['kind'] == 'github_import' and (not isinstance(result, dict) or result.get('status') != 'ready'
                                               or not result.get('commit')):
            raise TaskFailure('verification')
        if row['kind'] in ('research_report', 'document_extract','analysis') and (not isinstance(result, dict) or not result.get('verified')):
            raise TaskFailure('verification')
    except Stopped:
        return True
    except Exception as exc:
        attempts = tasks.get(task_id)['attempts']
        maximum = tasks.get(task_id)['contract'].get('limits', {}).get('max_attempts', 4)
        retry = isinstance(exc, Retryable) and attempts < maximum
        # Never persist provider messages, which can contain credentials.
        error = 'Transient operation failed' if retry else 'Task failed; inspect stage and service availability'
        if isinstance(exc, TaskFailure):
            error = str(exc)
        else:
            code = getattr(exc, 'code', None) or getattr(getattr(exc, 'response', None), 'status_code', None)
            if code in (401, 403):
                error = str(TaskFailure('credentials' if code == 401 else 'permissions'))
        with tasks.db() as db:
            db.execute('UPDATE tasks SET state=?,error=?,ready=?,updated=? '
                       'WHERE id=? AND state="running"',
                       ('waiting_retry' if retry else 'failed', error,
                        time.time() + min(60, 2 ** attempts), time.time(), task_id))
        tasks.event(task_id, 'execution', 'waiting_retry' if retry else 'failed', error)
    else:
        with tasks.db() as db:
            final_state = 'partial' if isinstance(result, dict) and result.get('partial') else 'completed'
            db.execute('UPDATE tasks SET state=?,result=?,error=NULL,updated=? '
                       'WHERE id=? AND state="running"', (final_state, json.dumps(result), time.time(), task_id))
        tasks.event(task_id, 'execution', final_state)
    return True


def serve(tasks, handlers):
    import os
    if hasattr(os, 'sched_setaffinity'):
        os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})
    if hasattr(os, 'setpriority') and os.getpriority(os.PRIO_PROCESS, 0) < 10:
        os.setpriority(os.PRIO_PROCESS, 0, 10)
    for name in ('OMP_THREAD_LIMIT','OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
        os.environ[name] = '1'
    # OS releases this lock after a crash. A second worker cannot steal active jobs.
    with tasks.path.with_suffix('.worker.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tasks.db() as db:
            db.execute('UPDATE tasks SET state="queued" WHERE state="running"')
        while True:
            if not run_one(tasks, handlers):
                time.sleep(0.25)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('worker', 'list', 'status', 'pause', 'resume', 'cancel', 'inbox'))
    parser.add_argument('task_id', nargs='?')
    args = parser.parse_args()
    from me4_github_mcp import tasks, github_job
    from app.remote_repositories import repository_job
    from app.goals import research_job
    from app.import_pipeline import import_job
    from app.document_pipeline import extraction_job
    from app.analysis_execution import analysis_job
    from app.dataset_publish import dataset_job
    if args.action == 'worker':
        serve(tasks, {'github_import': github_job, 'repository_change': repository_job,
                      'research_report': research_job, 'file_import': import_job,
                      'document_extract': extraction_job,'analysis':analysis_job,'dataset_publish':dataset_job})
        return
    if args.action == 'list':
        result = tasks.list()
    elif args.action == 'inbox':
        result = tasks.inbox()
    elif args.action == 'status':
        result = tasks.get(args.task_id)
    else:
        result = tasks.control(args.task_id, args.action)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    # Keep exception identities consistent with handlers importing app.task_engine.
    from app.task_engine import main as canonical_main
    canonical_main()
