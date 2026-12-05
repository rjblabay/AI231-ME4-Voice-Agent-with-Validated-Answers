import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from app.office_edit import W, parse_edit
from tests.support.replay import Replay


class OfficeVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_copy_is_readable_and_original_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            workspace=root/'workspace'
            workspace.mkdir()
            original=workspace/'Demo.docx'
            with zipfile.ZipFile(original,'w') as z:
                z.writestr('word/document.xml',f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>Original</w:t></w:r></w:p></w:body></w:document>')
                z.writestr('word/styles.xml','<styles/>')
            before=original.read_bytes()
            replay=Replay(root)
            with patch.dict(os.environ,{'ME3_FILE_WORKSPACE':str(workspace)}),patch('app.office_edit.ROOT',root):
                self.assertIn('Demo-edited.docx',await replay.turn('Change paragraph 1 in Demo.docx to New paragraph'))
                self.assertIn('outside',await replay.turn('Change paragraph 20 in Demo.docx to New paragraph'))
                self.assertIn('Demo-edited-2.docx',await replay.turn('Change paragraph 1 in Demo.docx to Second copy'))
            self.assertEqual(before,original.read_bytes())
            with zipfile.ZipFile(workspace/'Demo-edited.docx') as z:
                self.assertEqual('New paragraph',''.join(ET.fromstring(z.read('word/document.xml')).itertext()))
                self.assertEqual(b'<styles/>',z.read('word/styles.xml'))
            self.assertFalse(any(t['general_fallback'] or t['error'] for t in replay.trace))

    def test_questions_and_negations_do_not_trigger_writes(self):
        for text in ['What is in cell B7 of Budget?', 'Do not set slide 1 title in Demo to Draft',
                     'Send me a message saying change paragraph 1 in Demo to Draft']:
            self.assertIsNone(parse_edit(text))
