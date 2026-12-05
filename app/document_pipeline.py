"""Durable document-unit checkpoints and resource-bounded parser execution."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import sqlite3
import subprocess
import sys
import time

from app.import_pipeline import Imports, digest, ROOT
from app.task_engine import Tasks, Stopped, TaskFailure

VERSION = 1


class Documents:
    def __init__(self, root=None):
        self.root = Path(root or ROOT / 'data/documents')
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS files (import_id TEXT, file_id TEXT, path TEXT, sha256 TEXT, '
                       'kind TEXT, state TEXT, total_units INTEGER, error TEXT, metrics TEXT, '
                       'PRIMARY KEY(import_id,file_id))')
            db.execute('CREATE TABLE IF NOT EXISTS units (import_id TEXT,file_id TEXT,unit INTEGER, '
                       'state TEXT,gaps INTEGER,data TEXT,PRIMARY KEY(import_id,file_id,unit))')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.root / 'documents.sqlite3', timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db: yield db
        finally: db.close()

    def register(self, import_id, file_id, path, sha, kind):
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO files VALUES (?,?,?,?,?,"queued",NULL,NULL,NULL)',
                       (import_id, file_id, path, sha, kind))

    def state(self, import_id, file_id, state, total=None, error=None, metrics=None):
        with self.db() as db:
            db.execute('UPDATE files SET state=?,total_units=COALESCE(?,total_units),error=?,metrics=? '
                       'WHERE import_id=? AND file_id=?',
                       (state, total, error, json.dumps(metrics) if metrics else None, import_id, file_id))

    def completed(self, import_id, file_id):
        with self.db() as db:
            return {r[0] for r in db.execute('SELECT unit FROM units WHERE import_id=? AND file_id=? AND state="done"',
                                            (import_id, file_id))}

    def save(self, import_id, file_id, unit, data):
        retryable = any(g in ('ocr_unavailable', 'ocr_timeout', 'ocr_error', 'unit_error', 'table_detection_error') for g in data['gaps'])
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO units VALUES (?,?,?,?,?,?)',
                       (import_id, file_id, unit, 'retryable' if retryable else 'done', len(data['gaps']), json.dumps(data)))

    def finish(self, import_id, file_id, total, metrics):
        with self.db() as db:
            row = db.execute('SELECT COUNT(*),COALESCE(SUM(gaps),0) FROM units WHERE import_id=? AND file_id=?',
                             (import_id, file_id)).fetchone()
        self.state(import_id, file_id, 'partial' if row[1] or row[0] != total else 'extracted', total, metrics=metrics)

    def summary(self, import_id):
        with self.db() as db:
            rows = db.execute('SELECT f.*,COUNT(u.unit) completed_units,COALESCE(SUM(u.gaps),0) gap_count FROM files f '
                              'LEFT JOIN units u ON f.import_id=u.import_id AND f.file_id=u.file_id WHERE f.import_id=? '
                              'GROUP BY f.file_id ORDER BY f.path', (import_id,)).fetchall()
        files = [dict(r) for r in rows]
        for item in files:
            item['metrics'] = json.loads(item['metrics']) if item['metrics'] else None
        return {'import_id': import_id, 'files': files, 'completed_units': sum(f['completed_units'] for f in files),
                'total_units': sum(f['total_units'] or 0 for f in files),
                'unknown_total_files': sum(f['total_units'] is None for f in files),
                'gap_count': sum(f['gap_count'] for f in files),
                'coverage_complete': bool(files) and all(f['state'] == 'extracted' for f in files),
                'indexed': False, 'class_ready': False}


def job_id(import_id):
    return hashlib.sha256((import_id + ':documents:' + str(VERSION)).encode()).hexdigest()[:32]


def enqueue(import_id):
    store = Imports()
    manifest_path = store.folder(import_id) / 'manifest.json'
    collection = store.root / 'collections' / (import_id + '.json')
    if not manifest_path.exists() and collection.is_file():
        manifest_path.parent.mkdir(mode=0o700, exist_ok=True)
        temporary = manifest_path.with_suffix('.tmp')
        temporary.write_bytes(collection.read_bytes()); temporary.replace(manifest_path)
    if not manifest_path.is_file(): raise ValueError('The import must be verified/extracted first')
    return Tasks(store.root.parent / 'tasks/tasks.sqlite3').create(
        'document_extract', 'Extract documents and OCR imported files', {'import_id': import_id}, task_id=job_id(import_id),
        contract={'version': 1, 'goal': 'Extract verified documents with locators and coverage',
                  'authorization': 'Accepted document import', 'scope': {'import_id': import_id, 'local_processing_only': True},
                  'limits': {'max_steps': 20005, 'max_attempts': 3, 'parser_memory_mb': 1536,
                             'parser_cpus': 1, 'file_wall_seconds': 1800},
                  'done_when': ['all source files accounted for', 'unit checkpoints and coverage report saved'],
                  'session_id': 'voice'})


def child_limits(parent_pid):
    def apply():
        os.nice(10)
        if hasattr(os, 'sched_setaffinity'):
            os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})
        resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2, 1536 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (1700, 1750))
        if sys.platform.startswith('linux'):
            ctypes.CDLL(None).prctl(1, signal.SIGKILL)
            if os.getppid() != parent_pid: os._exit(120)
    return apply


def parent_death(parent_pid):
    def apply():
        if sys.platform.startswith('linux'):
            ctypes.CDLL(None).prctl(1, signal.SIGKILL)
            if os.getppid() != parent_pid: os._exit(120)
    return apply


def run_parser(context, request_path, seconds=1800):
    env = {**os.environ, 'OMP_THREAD_LIMIT': '1', 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
           'MKL_NUM_THREADS': '1', 'NUMEXPR_NUM_THREADS': '1', 'ME4_PARSER_PARENT': str(os.getpid())}
    command = [sys.executable, '-m', 'app.document_extract', str(request_path)]
    started = time.monotonic()
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               env=env, start_new_session=True)
    try:
        while process.poll() is None:
            context.check()
            if time.monotonic()-started > seconds: raise TimeoutError('Parser wall-time limit')
            time.sleep(0.15)
        return process.returncode, time.monotonic()-started
    finally:
        if process.poll() is None:
            try: os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError: pass
            try: process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try: os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                process.wait(timeout=2)


def extraction_job(context, payload):
    import_id = payload['import_id']
    imports = Imports()
    folder = imports.folder(import_id)
    manifest = json.loads((folder / 'manifest.json').read_text())
    if not manifest.get('hash_verified'): raise TaskFailure('verification')
    base = Path(manifest.get('storage_root', folder)).resolve()
    allowed = [ROOT / 'data', Path.home() / '.cache/huggingface/hub']
    if not any(base.is_relative_to(p.resolve()) for p in allowed): raise TaskFailure('verification')
    documents = Documents()
    requests = documents.root / import_id / 'requests'
    requests.mkdir(parents=True, exist_ok=True)
    for member in manifest['members']:
        context.check()
        if member['path'].casefold().endswith('.zip'): continue
        path = (base / member['stored_path']).resolve(strict=True)
        if not any(path.is_relative_to(p.resolve()) for p in allowed): raise TaskFailure('verification')
        sha = member['sha256']
        file_id = hashlib.sha256((member['path'] + sha).encode()).hexdigest()[:24]
        kind = Path(member['path']).suffix.lower().lstrip('.')
        documents.register(import_id, file_id, member['path'], sha, kind)
        context.step('verify_source_' + file_id,
                     lambda path=path, sha=sha: {'sha256': sha} if digest(path) == sha else _invalid_source())
        request = {'import_id': import_id, 'file_id': file_id, 'path': str(path), 'kind': kind,
                   'source_path': member['path'], 'sha256': sha, 'archive_chain': member.get('archive_chain', []),
                   'output_root': str(documents.root), 'max_figures_per_page': 2, 'ocr_seconds': 20}
        request_path = requests / (file_id + '.json')
        request_path.write_text(json.dumps(request))
        with context.tasks.db() as db:
            db.execute('UPDATE tasks SET stage=? WHERE id=?', ('extract ' + member['path'], context.task_id))
        context.tasks.event(context.task_id, 'extract_file', 'started', file_id)
        try:
            code, elapsed = run_parser(context, request_path)
        except Stopped: raise
        except TimeoutError:
            documents.state(import_id, file_id, 'partial', error='parser_wall_time_limit')
            context.tasks.event(context.task_id, 'extract_file', 'failed', 'parser_wall_time_limit')
        else:
            if code != 0:
                documents.state(import_id, file_id, 'partial', error='parser_resource_limit_or_error')
            else:
                with documents.db() as db:
                    retryable = db.execute('SELECT COUNT(*) FROM units WHERE import_id=? AND file_id=? AND state="retryable"',
                                           (import_id,file_id)).fetchone()[0]
                if retryable:
                    context.tasks.event(context.task_id, 'extract_file', 'retrying', 'retryable OCR/unit gaps; successful units retained')
                    try:
                        code, retry_seconds = run_parser(context, request_path)
                        elapsed += retry_seconds
                        if code != 0: documents.state(import_id, file_id, 'partial', error='parser_retry_failed')
                    except TimeoutError:
                        documents.state(import_id, file_id, 'partial', error='parser_retry_wall_time_limit')
            if digest(path) != sha:
                documents.state(import_id, file_id, 'partial', error='source_changed_during_extraction')
            context.tasks.event(context.task_id, 'extract_file', 'saved', json.dumps({'file_id': file_id, 'seconds': round(elapsed, 3), 'return_code': code}))
    summary = documents.summary(import_id)
    summary['source_coverage_notes'] = manifest.get('coverage_notes', [])
    if summary['source_coverage_notes']: summary['coverage_complete'] = False
    path = folder / 'extraction.json'
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(summary, indent=2)); temporary.replace(path)
    return {'verified': True, 'partial': not summary['coverage_complete'], 'import_id': import_id,
            'completed_units': summary['completed_units'], 'gap_count': summary['gap_count'],
            'report': str(path), 'indexed': False, 'class_ready': False}


def _invalid_source():
    raise TaskFailure('verification')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('start', 'status', 'read'))
    parser.add_argument('import_id')
    parser.add_argument('--file-id')
    parser.add_argument('--unit', type=int, default=1)
    args = parser.parse_args()
    if args.action == 'start': result = enqueue(args.import_id)
    elif args.action == 'status': result = Documents().summary(args.import_id)
    else:
        with Documents().db() as db:
            row = db.execute('SELECT data FROM units WHERE import_id=? AND file_id=? AND unit=?',
                             (args.import_id, args.file_id, args.unit)).fetchone()
        result = json.loads(row[0]) if row else None
    print(json.dumps(result, indent=2))


if __name__ == '__main__': main()
