"""Shared, durable acquisition manifests and bounded ZIP processing."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CHUNK = 2 * 1024 * 1024
SOURCES = {'dashboard', 'ssh', 'mac', 'usb', 'url', 'github', 'huggingface'}


@dataclass(frozen=True)
class Limits:
    upload_bytes: int = 2 * 1024**3
    expanded_bytes: int = 2 * 1024**3
    files: int = 10000
    depth: int = 2
    ratio: int = 200
    reserve_bytes: int = 512 * 1024**2


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(CHUNK), b''): h.update(block)
    return h.hexdigest()


class Imports:
    def __init__(self, root=None, limits=None):
        self.root = Path(root or ROOT / 'data/imports')
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.limits = limits or Limits()
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS uploads (id TEXT PRIMARY KEY, name TEXT, size INTEGER, '
                       'sha256 TEXT, source TEXT, locator TEXT, received INTEGER DEFAULT 0, '
                       'state TEXT DEFAULT "uploading", updated REAL)')

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.root / 'imports.sqlite3', timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def folder(self, import_id):
        if not re.fullmatch(r'[a-f0-9]{32}', import_id): raise ValueError('Invalid import ID')
        path = self.root / import_id
        if path.is_symlink(): raise ValueError('Invalid staging directory')
        return path

    @contextmanager
    def lock(self, import_id):
        folder = self.folder(import_id)
        if not folder.is_dir(): raise ValueError('Unknown import')
        with (folder / 'lock').open('a') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield folder

    def create(self, name, size, sha256, source='dashboard', locator=''):
        if (not isinstance(name, str) or not name or len(name) > 240 or '/' in name or '\\' in name
                or name in ('.', '..') or any(ord(c) < 32 for c in name)):
            raise ValueError('Use a plain filename')
        if type(size) is not int or not 0 <= size <= self.limits.upload_bytes:
            raise ValueError('File exceeds the upload size policy')
        if not re.fullmatch(r'[a-f0-9]{64}', sha256) or source not in SOURCES:
            raise ValueError('Invalid SHA-256 or source')
        import_id = hashlib.sha256(json.dumps([name, size, sha256, source, locator]).encode()).hexdigest()[:32]
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT id FROM uploads WHERE id=?', (import_id,)).fetchone()
            if not old:
                reserved = db.execute('SELECT COALESCE(SUM(size-received),0) FROM uploads WHERE state="uploading"').fetchone()[0]
                if size + reserved + self.limits.reserve_bytes > shutil.disk_usage(self.root).free:
                    raise ValueError('Insufficient staging storage')
                self.folder(import_id).mkdir(mode=0o700, exist_ok=True)
                (self.folder(import_id) / 'upload.part').touch(mode=0o600, exist_ok=True)
                db.execute('INSERT INTO uploads(id,name,size,sha256,source,locator,updated) VALUES (?,?,?,?,?,?,?)',
                           (import_id, name, size, sha256, source, locator[:2000], time.time()))
        return self.status(import_id)

    def status(self, import_id, include_manifest=True):
        self.folder(import_id)
        with self.db() as db:
            row = db.execute('SELECT * FROM uploads WHERE id=?', (import_id,)).fetchone()
        if row is None: raise ValueError('Unknown import')
        item = dict(row)
        path = self.folder(import_id) / 'manifest.json'
        if include_manifest and path.exists():
            manifest = json.loads(path.read_text())
            item['manifest'] = {'stage': manifest['stage'], 'files': len(manifest['members']),
                                'hash_verified': manifest['hash_verified']}
        item['indexed'] = False
        item['class_ready'] = False
        return item

    def list(self):
        with self.db() as db:
            ids = [r[0] for r in db.execute('SELECT id FROM uploads ORDER BY updated DESC LIMIT 100')]
        return [self.status(i, include_manifest=False) for i in ids]

    def reset(self, import_id):
        with self.lock(import_id) as folder:
            if self.status(import_id)['state'] != 'hash_mismatch':
                raise ValueError('Only a hash-mismatched transfer can be restarted')
            with (folder / 'upload.part').open('wb') as stream:
                stream.flush(); os.fsync(stream.fileno())
            with self.db() as db:
                db.execute('UPDATE uploads SET received=0,state="uploading",updated=? WHERE id=?',
                           (time.time(), import_id))
            failure = folder / 'failure.json'
            if failure.exists(): failure.rename(folder / ('prior-failure-' + str(time.time_ns()) + '.json'))
        return self.status(import_id)

    def chunk(self, import_id, offset, data):
        if type(offset) is not int or offset < 0 or not 0 < len(data) <= CHUNK:
            raise ValueError('Invalid chunk offset or size')
        with self.lock(import_id) as folder, self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM uploads WHERE id=?', (import_id,)).fetchone()
            if row is None or row['state'] != 'uploading': raise ValueError('Import is not accepting chunks')
            received = row['received']
            path = folder / 'upload.part'
            if path.is_symlink(): raise ValueError('Invalid staging file')
            with path.open('r+b' if path.exists() else 'w+b') as stream:
                if path.stat().st_size < received: raise ValueError('Staging file is shorter than its checkpoint')
                stream.truncate(received)  # discard only an uncommitted append after a crash
                if offset < received and offset + len(data) <= received:
                    stream.seek(offset)
                    if stream.read(len(data)) != data: raise ValueError('Conflicting retried chunk')
                else:
                    if offset != received or received + len(data) > row['size']:
                        raise ValueError('Chunk offset conflicts with saved progress')
                    if len(data) + self.limits.reserve_bytes > shutil.disk_usage(self.root).free:
                        raise ValueError('Insufficient staging storage')
                    stream.seek(received)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                    db.execute('UPDATE uploads SET received=?,updated=? WHERE id=?',
                               (received + len(data), time.time(), import_id))
        return self.status(import_id)

    def enqueue(self, import_id):
        item = self.status(import_id)
        if item['received'] != item['size']: raise ValueError('Transfer is incomplete')
        from app.task_engine import Tasks
        tasks = Tasks(ROOT / 'data/tasks/tasks.sqlite3')
        job = tasks.create('file_import', 'Verify and extract ' + item['name'], {'import_id': import_id},
                           task_id=import_id, contract={'version': 1, 'goal': 'Prepare imported files through extraction',
                           'authorization': 'Explicit local upload/import', 'scope': {'import_id': import_id},
                           'limits': {'max_steps': 5, 'max_attempts': 1}, 'done_when': ['SHA-256 verified', 'safe extraction manifest saved']})
        if job['state'] == 'failed' and item['state'] == 'uploading':
            job = tasks.control(job['task_id'], 'resume')
        return {'import': item, 'task_id': job['task_id'], 'task_state': job['state']}

    def process(self, import_id):
        with self.lock(import_id) as folder:
            item = self.status(import_id)
            manifest = folder / 'manifest.json'
            if manifest.exists():
                result = json.loads(manifest.read_text())
                self._state(import_id, result['stage'])
                return result
            path = folder / 'upload.part'
            if item['received'] != item['size'] or path.stat().st_size != item['size']:
                raise ValueError('Transfer is incomplete')
            self._state(import_id, 'verifying')
            if digest(path) != item['sha256']:
                self._state(import_id, 'hash_mismatch')
                raise ValueError('Uploaded file does not match source SHA-256')
            members = []
            if item['name'].casefold().endswith('.zip'):
                self._state(import_id, 'extracting')
                with tempfile.TemporaryDirectory(prefix='extract-', dir=folder) as temporary:
                    staging = Path(temporary) / 'contents'
                    staging.mkdir()
                    self._extract(path, staging, [], members, {'bytes': 0, 'files': 0}, 0)
                    target = folder / 'contents'
                    if target.exists():
                        # A prior worker may have renamed completed extraction before saving its manifest.
                        old = folder / ('recovered-' + str(time.time_ns()))
                        target.rename(old)
                    staging.rename(target)
                state = 'extracted'
            else:
                members = [{'path': item['name'], 'stored_path': 'upload.part', 'size': item['size'],
                            'sha256': item['sha256'], 'archive_chain': [], 'processing': 'pending_index'}]
                state = 'verified'
            result = {'schema_version': 1, 'import_id': import_id, 'source': {'kind': item['source'],
                      'locator': item['locator'], 'name': item['name'], 'size': item['size'], 'sha256': item['sha256']},
                      'storage_root': str(folder), 'hash_verified': True, 'stage': state,
                      'members': members, 'indexed': False, 'class_ready': False}
            temporary = folder / 'manifest.tmp'
            temporary.write_text(json.dumps(result, indent=2))
            temporary.replace(manifest)
            self._state(import_id, state)
            return result

    def _state(self, import_id, state):
        with self.db() as db:
            db.execute('UPDATE uploads SET state=?,updated=? WHERE id=?', (state, time.time(), import_id))

    def _extract(self, archive, destination, chain, members, budget, depth, base=None):
        base = base or destination
        if depth > self.limits.depth: raise ValueError('Nested archive depth exceeds policy')
        names = set()
        with zipfile.ZipFile(archive) as zip_file:
            for entry in zip_file.infolist():
                name = entry.filename
                parts = PurePosixPath(name).parts
                if (not name or '\\' in name or '\x00' in entry.orig_filename or name.startswith('/')
                        or ':' in name or '..' in parts or any(p in ('', '.') for p in name.rstrip('/').split('/'))):
                    raise ValueError('Unsafe archive path')
                if name.rstrip('/') in names: raise ValueError('Duplicate archive destination')
                names.add(name.rstrip('/'))
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise ValueError('Archive links or special files are not allowed')
                if entry.flag_bits & 1: raise ValueError('Encrypted archives are not supported')
                if entry.file_size > self.limits.expanded_bytes or entry.file_size > max(1, entry.compress_size) * self.limits.ratio:
                    raise ValueError('Archive expansion exceeds policy')
                target = destination.joinpath(*parts)
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                budget['files'] += 1
                if budget['files'] > self.limits.files: raise ValueError('Archive file count exceeds policy')
                if entry.file_size + budget['bytes'] > self.limits.expanded_bytes:
                    raise ValueError('Expanded archive exceeds byte budget')
                if entry.file_size + self.limits.reserve_bytes > shutil.disk_usage(destination).free:
                    raise ValueError('Insufficient extraction storage')
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                with zip_file.open(entry) as source, target.open('xb') as output:
                    os.chmod(target, 0o600)
                    while True:
                        block = source.read(CHUNK)
                        if not block: break
                        budget['bytes'] += len(block)
                        if budget['bytes'] > self.limits.expanded_bytes: raise ValueError('Actual expansion exceeds policy')
                        output.write(block)
                        h.update(block)
                relative = '/'.join(chain + [name])
                members.append({'path': relative, 'size': entry.file_size, 'sha256': h.hexdigest(),
                                'stored_path': 'contents/' + target.relative_to(base).as_posix(),
                                'archive_chain': chain, 'processing': 'pending_index'})
                if name.casefold().endswith('.zip'):
                    nested = target.with_name(target.name + '.contents')
                    nested.mkdir()
                    self._extract(target, nested, chain + [name], members, budget, depth+1, base)


def import_job(context, payload):
    store = Imports()
    try:
        manifest = context.step('verify_and_extract', lambda: store.process(payload['import_id']))
    except (ValueError, zipfile.BadZipFile, RuntimeError) as exc:
        # Own policy errors are fixed strings; ZIP library exception text may contain attacker filenames.
        message = str(exc) if type(exc) is ValueError else 'Corrupt or encrypted ZIP archive'
        (store.folder(payload['import_id']) / 'failure.json').write_text(json.dumps({'error': message[:200]}))
        from app.task_engine import TaskFailure
        raise TaskFailure('import') from None
    from app.document_pipeline import enqueue
    extraction = enqueue(payload['import_id'])
    return {'status': 'verified', 'import_id': payload['import_id'], 'stage': manifest['stage'],
            'extraction_task_id': extraction['task_id'],
            'manifest': str(store.folder(payload['import_id']) / 'manifest.json'),
            'files': len(manifest['members']), 'indexed': False, 'class_ready': False}


def adopt(path, source='usb', locator=None):
    path = Path(path).resolve(strict=True)
    if not path.is_file(): raise ValueError('Choose one regular file or ZIP')
    before = path.stat()
    sha = digest(path)
    store = Imports()
    item = store.create(path.name, before.st_size, sha, source, locator or str(path))
    if item['state'] == 'uploading':
        with path.open('rb') as stream:
            stream.seek(item['received'])
            while block := stream.read(CHUNK):
                item = store.chunk(item['id'], item['received'], block)
        if (path.stat().st_size, path.stat().st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise ValueError('Source changed during import')
    return store.enqueue(item['id'])


def register_directory(source, locator, revision, directory, known_files=None):
    """Put existing GitHub/HF acquisition results into the same manifest contract.

    ZIP members use the same verified-staging/extraction worker as browser/SSH files.
    Existing repository paths are retained; repository code is never executed.
    """
    if source not in SOURCES: raise ValueError('Unknown source')
    base = Path(directory).resolve(strict=True)
    store = Imports()
    members, notes = [], []
    known = {item['path']: item for item in known_files or []}
    def directory_files():
        for directory, folders, files in os.walk(base, followlinks=False):
            folders[:] = sorted(f for f in folders if f != '.git' and not (Path(directory) / f).is_symlink())
            for name in sorted(files): yield Path(directory) / name
    paths = (base / name for name in known) if known_files is not None else directory_files()
    total_bytes = 0
    for path in paths:
        if '.git' in path.relative_to(base).parts or not path.is_file(): continue
        if len(members) >= store.limits.files:
            notes.append('File-count policy reached; collection coverage is incomplete'); break
        if path.is_symlink():
            if source != 'huggingface' or not path.resolve().is_relative_to(base.parents[1]):
                notes.append('Symlink skipped: ' + path.relative_to(base).as_posix()); continue
        relative = path.relative_to(base).as_posix()
        size = path.stat().st_size
        total_bytes += size
        entry = {'path': relative, 'stored_path': relative, 'size': size,
                 'sha256': known.get(relative, {}).get('sha256'), 'archive_chain': [], 'processing': 'pending_index'}
        if size > store.limits.upload_bytes or total_bytes > store.limits.expanded_bytes:
            entry.update(sha256=None, processing='blocked_by_size_policy')
            members.append(entry)
            notes.append('Size policy reached; collection coverage is incomplete')
            continue
        if entry['sha256'] is None and size <= store.limits.upload_bytes:
            entry['sha256'] = digest(path)
        if relative.casefold().endswith('.zip'):
            try:
                child = adopt(path, source, locator + '@' + revision + ':' + relative)
                entry.update(child_import=child['import']['id'], processing='archive_preparation_queued')
            except (ValueError, OSError):
                entry['processing'] = 'blocked_by_import_policy'
        members.append(entry)
    collection_id = hashlib.sha256(json.dumps([source, locator, revision]).encode()).hexdigest()[:32]
    result = {'schema_version': 1, 'import_id': collection_id,
              'source': {'kind': source, 'locator': locator, 'revision': revision},
              'storage_root': str(base), 'stage': 'acquired', 'members': members, 'coverage_notes': notes,
              'hash_verified': all(bool(m.get('sha256')) for m in members), 'indexed': False, 'class_ready': False}
    folder = store.root / 'collections'
    folder.mkdir(exist_ok=True)
    path = folder / (collection_id + '.json')
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2)); temporary.replace(path)
    if result['hash_verified'] and members:
        from app.document_pipeline import enqueue
        enqueue(collection_id)
    return str(path)


def download_url(url, name=None):
    """Bounded direct HTTPS acquisition; browser/SSH remains the resume path for redirects."""
    import http.client
    import socket
    from urllib.parse import unquote, urlunparse
    from app.research_sources import public_addresses
    parsed, addresses = public_addresses(url)
    store = Imports()
    connection = http.client.HTTPSConnection(parsed.hostname, timeout=20)
    connection._create_connection = lambda address, timeout=20, source_address=None: socket.create_connection(
        (addresses[0], 443), timeout, source_address)
    try:
        target = parsed.path or '/'
        if parsed.query: target += '?' + parsed.query
        connection.request('GET', target, headers={'User-Agent': 'ME4-import/1.0', 'Accept-Encoding': 'identity'})
        response = connection.getresponse()
        if response.status != 200: raise ValueError('URL unavailable or redirected; download on Mac and transfer instead')
        length = response.getheader('Content-Length')
        if length and int(length) > store.limits.upload_bytes: raise ValueError('URL file exceeds size policy')
        filename = name or unquote(Path(parsed.path).name) or 'download.bin'
        if '/' in filename or '\\' in filename: raise ValueError('Invalid download filename')
        with tempfile.TemporaryDirectory(prefix='url-', dir=store.root) as temporary:
            local = Path(temporary) / filename
            total = 0
            deadline = time.monotonic() + 1800
            with local.open('wb') as output:
                while block := response.read1(CHUNK):
                    if time.monotonic() >= deadline: raise ValueError('URL download time budget reached')
                    total += len(block)
                    if total > store.limits.upload_bytes or len(block)+store.limits.reserve_bytes > shutil.disk_usage(store.root).free:
                        raise ValueError('Download size/storage policy reached')
                    output.write(block)
            if length and total != int(length): raise ValueError('Incomplete URL download')
            locator = urlunparse(parsed._replace(query='', fragment=''))
            return adopt(local, 'url', locator)
    finally:
        connection.close()


def exact(stream, size):
    chunks = bytearray()
    while len(chunks) < size:
        block = stream.read(size-len(chunks))
        if not block: raise EOFError('Transfer interrupted; committed progress retained')
        chunks.extend(block)
    return bytes(chunks)


def receive():
    def reply(value):
        sys.stdout.write(json.dumps(value) + '\n'); sys.stdout.flush()
    store = Imports()
    metadata = json.loads(sys.stdin.buffer.readline(4096))
    item = store.create(**metadata)
    reply(item)
    try:
        while True:
            size, offset = struct.unpack('!IQ', exact(sys.stdin.buffer, 12))
            if size == 0:
                reply(store.enqueue(item['id'])); return
            if size > CHUNK: raise ValueError('Chunk too large')
            item = store.chunk(item['id'], offset, exact(sys.stdin.buffer, size))
            reply({'received': item['received']})
    except EOFError:
        return


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('receive', 'adopt', 'url', 'status', 'process'))
    parser.add_argument('target', nargs='?')
    parser.add_argument('--source', default='usb', choices=sorted(SOURCES))
    parser.add_argument('--name')
    args = parser.parse_args()
    if args.action == 'receive': receive(); return
    if args.action == 'adopt': result = adopt(args.target, args.source)
    elif args.action == 'url': result = download_url(args.target, args.name)
    elif args.action == 'process': result = Imports().process(args.target)
    else: result = Imports().status(args.target)
    print(json.dumps(result, indent=2))


if __name__ == '__main__': main()
