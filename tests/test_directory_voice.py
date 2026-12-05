import tempfile
import unittest
from pathlib import Path
from app.collections import Collections
from app.document_pipeline import Documents
from tests.support.replay import Replay


class DirectoryVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragment_and_corrections_read_the_same_bound_source_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            replay=Replay(tmp);root=Path(tmp)
            docs=Documents(root/'data/documents');store=Collections(root/'data/collections',docs)
            docs.register('a','directory','Directory.docx','source-hash','docx')
            texts=['018 · 7-Eleven Cedar Grove  [PH-018]','Address: 42 River Road',
                   'Region: North','Contacts: 12345','Opening hours: 24 hours','Branch Manager: Nia Patel — BS Economics, 5 yrs retail experience',
                   '019 · 7-Eleven Forest Gate  [PH-019]','Branch Manager: Kathleen Example']
            docs.save('a','directory',1,{'locator':{'source_path':'Directory.docx'},
                'segments':[{'kind':'text','text':text,'paragraph':i} for i,text in enumerate(texts,1)],'assets':[],'gaps':[]})
            docs.finish('a','directory',1,{});store.sync('a');store.select(replay.session,'a')
            for text in ('manager of Cedar Grove.',"That's for Forest Gate.",
                         'Cedar Grove, Nia Patel.','Cedar Grove, Kathleen Example.'):
                answer=await replay.turn(text)
                self.assertIn('Nia Patel',answer,(text,answer))
                self.assertNotIn('Kathleen',answer)
                self.assertFalse(replay.trace[-1]['general_fallback'])
                self.assertIsNone(replay.trace[-1]['error'])
            answer=await replay.turn('manager of Forest Gate.')
            self.assertIn('Kathleen Example',answer)
            self.assertNotIn('Nia Patel',answer)
            self.assertEqual(replay.tasks.list(),[])
            replay.save('directory-voice-corrections')
