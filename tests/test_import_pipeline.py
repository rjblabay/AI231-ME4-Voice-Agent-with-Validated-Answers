import hashlib
import io
from pathlib import Path
import stat
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from app.import_pipeline import Imports, Limits


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.store = Imports(self.root, Limits(reserve_bytes=0))

    def upload(self, data, name='notes.txt', store=None):
        store = store or self.store
        item = store.create(name, len(data), hashlib.sha256(data).hexdigest())
        if data: item = store.chunk(item['id'], 0, data)
        return item['id']

    def archive(self, files):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as z:
            for name, data in files: z.writestr(name, data)
        return stream.getvalue()

    def test_resumes_after_restart_and_retried_chunk_is_idempotent(self):
        data = b'abcdefgh'
        item = self.store.create('notes.txt', len(data), hashlib.sha256(data).hexdigest())
        self.store.chunk(item['id'], 0, b'abcd')
        reopened = Imports(self.root, Limits(reserve_bytes=0))
        self.assertEqual(reopened.create('notes.txt', len(data), hashlib.sha256(data).hexdigest())['received'], 4)
        self.assertEqual(reopened.chunk(item['id'], 0, b'abcd')['received'], 4)
        reopened.chunk(item['id'], 4, b'efgh')
        result = reopened.process(item['id'])
        self.assertTrue(result['hash_verified'])
        self.assertFalse(result['indexed'])
        self.assertFalse(result['class_ready'])

    def test_uncommitted_append_is_discarded_on_retry(self):
        data = b'abcdefgh'
        item = self.store.create('notes.txt', 8, hashlib.sha256(data).hexdigest())
        self.store.chunk(item['id'], 0, b'abcd')
        with (self.store.folder(item['id']) / 'upload.part').open('ab') as f: f.write(b'ef')
        self.store.chunk(item['id'], 4, b'efgh')
        self.assertTrue(self.store.process(item['id'])['hash_verified'])

    def test_hash_mismatch_never_marks_verified(self):
        item = self.store.create('notes.txt', 4, hashlib.sha256(b'good').hexdigest())
        self.store.chunk(item['id'], 0, b'evil')
        with self.assertRaises(ValueError): self.store.process(item['id'])
        self.assertEqual(self.store.status(item['id'])['state'], 'hash_mismatch')
        self.store.reset(item['id'])
        self.store.chunk(item['id'], 0, b'good')
        self.assertTrue(self.store.process(item['id'])['hash_verified'])

    def test_incomplete_and_conflicting_chunks_rejected(self):
        item = self.store.create('notes.txt', 8, hashlib.sha256(b'abcdefgh').hexdigest())
        self.store.chunk(item['id'], 0, b'abcd')
        with self.assertRaises(ValueError): self.store.chunk(item['id'], 0, b'xxxx')
        with self.assertRaises(ValueError): self.store.chunk(item['id'], 7, b'h')
        with self.assertRaises(ValueError): self.store.process(item['id'])

    def test_safe_nested_zip_preserves_locations_and_hashes(self):
        inner = self.archive([('chapter.txt', b'hello')])
        data = self.archive([('nested.zip', inner), ('notes.txt', b'world')])
        import_id = self.upload(data, 'reference.zip')
        result = self.store.process(import_id)
        self.assertEqual(result['stage'], 'extracted')
        member = next(m for m in result['members'] if m['path'] == 'nested.zip/chapter.txt')
        self.assertEqual(member['archive_chain'], ['nested.zip'])
        self.assertEqual((self.store.folder(import_id) / member['stored_path']).read_bytes(), b'hello')
        self.assertEqual(member['sha256'], hashlib.sha256(b'hello').hexdigest())

    def test_unsafe_paths_symlinks_duplicates_and_corruption_rejected(self):
        for name in ('../escape.txt', '/absolute.txt', 'C:/evil.txt', 'folder\\evil.txt'):
            import_id = self.upload(self.archive([(name, b'x')]), 'bad.zip')
            with self.assertRaises(ValueError): self.store.process(import_id)
        link = zipfile.ZipInfo('link')
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for data in (self.archive([(link, b'/etc/passwd')]), self.archive([('x', b'a'), ('x', b'b')])):
            import_id = self.upload(data, 'bad.zip')
            with self.assertRaises(ValueError): self.store.process(import_id)
        import_id = self.upload(b'not a zip', 'bad.zip')
        with self.assertRaises(zipfile.BadZipFile): self.store.process(import_id)

    def test_expansion_file_count_and_nested_depth_limits(self):
        policies = [(Limits(expanded_bytes=2, reserve_bytes=0), self.archive([('x', b'123')])),
                    (Limits(files=1, reserve_bytes=0), self.archive([('x', b'a'), ('y', b'b')])),
                    (Limits(depth=0, reserve_bytes=0), self.archive([('inner.zip', self.archive([('x', b'a')]))]))]
        for policy, data in policies:
            store = Imports(self.root / str(policy), policy)
            import_id = self.upload(data, 'limited.zip', store)
            with self.assertRaises(ValueError): store.process(import_id)

    def test_empty_file_and_source_kind_manifest(self):
        import_id = self.upload(b'')
        result = self.store.process(import_id)
        self.assertEqual(result['source']['kind'], 'dashboard')
        self.assertEqual(result['members'][0]['size'], 0)

    def test_insufficient_storage_and_compression_ratio_are_rejected(self):
        from types import SimpleNamespace
        with patch('app.import_pipeline.shutil.disk_usage', return_value=SimpleNamespace(free=1)):
            with self.assertRaises(ValueError):
                self.store.create('too-large.txt', 2, hashlib.sha256(b'ab').hexdigest())
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('repeated.txt', b'a' * 30000)
        import_id = self.upload(stream.getvalue(), 'compressed.zip')
        with self.assertRaises(ValueError): self.store.process(import_id)

    def test_encrypted_flag_and_crc_corruption_are_rejected(self):
        original = self.archive([('note.txt', b'payload')])
        encrypted = bytearray(original)
        encrypted[6] |= 1
        central = encrypted.index(b'PK\x01\x02')
        encrypted[central+8] |= 1
        import_id = self.upload(bytes(encrypted), 'encrypted.zip')
        with self.assertRaises(ValueError): self.store.process(import_id)
        corrupt = original.replace(b'payload', b'corrupt', 1)
        import_id = self.upload(corrupt, 'corrupt.zip')
        with self.assertRaises(zipfile.BadZipFile): self.store.process(import_id)

    def test_external_routes_register_the_same_manifest_and_queue_zip_processing(self):
        import json
        from app import import_pipeline as pipeline
        source = self.root / 'repository'; source.mkdir()
        (source / 'README.md').write_text('source')
        (source / 'docs.zip').write_bytes(self.archive([('inside.txt', b'evidence')]))
        with patch.object(pipeline, 'ROOT', self.root), patch.object(pipeline, 'adopt', return_value={'import': {'id': 'a'*32}}) as adopt, patch('app.document_pipeline.enqueue') as extract:
            for kind in ('github', 'huggingface'):
                path = pipeline.register_directory(kind, 'owner/repo', 'revision', source)
                manifest = json.loads(Path(path).read_text())
                self.assertEqual(manifest['schema_version'], 1)
                self.assertEqual(manifest['source']['kind'], kind)
                self.assertFalse(manifest['indexed'])
                self.assertEqual(next(m for m in manifest['members'] if m['path']=='docs.zip')['child_import'], 'a'*32)
            self.assertEqual(adopt.call_count, 2)
            self.assertEqual(extract.call_count, 2)
