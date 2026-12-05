import tempfile
import unittest
from pathlib import Path
from app.collections import Collections
from app.document_pipeline import Documents
from tests.support.replay import Replay


class FollowupTests(unittest.IsolatedAsyncioTestCase):
    async def test_followups_use_latest_answer_and_recheck_current_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            replay=Replay(root)
            docs=Documents(root/'data/documents')
            store=Collections(root/'data/collections',docs)
            docs.register('school','courses','courses.pdf','hash','pdf')
            def index(parent):
                docs.save('school','courses',2,{'locator':{'source_path':'courses.pdf','page':2},
                    'segments':[{'kind':'table','rows':[['Course Code','Prerequisite'],['CS 320',parent],[parent,'None']]}],'gaps':[]})
                docs.finish('school','courses',2,{})
                store.sync('school')
            index('CS 210')
            store.select(replay.session,'school')
            result=await replay.turn('What is 17% of 240?')
            self.assertIn('40.80',result)
            self.assertEqual(await replay.turn('What?'),result)
            self.assertIn('CS 320 requires CS 210',await replay.turn('Trace the prerequisites of CS 320.'))
            self.assertIn('CS 320 requires CS 210',await replay.turn('Pardon?'))
            index('MA 200')
            self.assertIn('CS 320 requires MA 200',await replay.turn('Can you check again?'))
            self.assertFalse(any(t['general_fallback'] or t['error'] or t['tasks'] for t in replay.trace))
