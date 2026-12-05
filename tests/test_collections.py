import json
from pathlib import Path
import tempfile
import unittest

from app.document_pipeline import Documents
from app.collections import Collections


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.docs = Documents(Path(self.temp.name)/'documents')
        self.store = Collections(Path(self.temp.name)/'collections', self.docs)
        self.docs.register('a'*32, 'f1', 'book.pdf', 'b'*64, 'pdf')

    def page(self, number, text, gaps=None):
        self.docs.save('a'*32, 'f1', number, {'locator': {'source_path':'book.pdf','page':number,
                        'source_sha256':'b'*64,'archive_chain':['book.zip']},
                        'segments':[{'kind':'text','text':text,'line_start':1,'line_end':2}],
                        'assets':[], 'gaps':gaps or []})

    def test_progressive_index_and_restart_do_not_duplicate(self):
        self.docs.state('a'*32,'f1','processing',2)
        self.page(1,'Gradient clipping prevents exploding gradients.')
        status=self.store.sync('a'*32)
        self.assertEqual(status['indexed_units'],1)
        self.assertEqual(status['status'],'building')
        found=self.store.search('a'*32,'gradient clipping')
        self.assertEqual(found[0]['locator']['page'],1)
        self.assertEqual(found[0]['locator']['archive_chain'],['book.zip'])
        evidence=found[0]['id']
        self.page(2,'Batch normalization normalizes activations.')
        self.docs.finish('a'*32,'f1',2,{})
        self.store.sync('a'*32)
        reopened=Collections(self.store.root,self.docs); reopened.sync('a'*32)
        self.assertEqual(len(list(reopened.records('a'*32))),2)
        self.assertEqual(reopened.read(evidence)['text'],found[0]['text'])
        self.assertEqual(reopened.status('a'*32)['status'],'ready')

    def test_changed_page_removes_old_search_hits_and_invalidates_id(self):
        self.page(1,'obsoletequartz');self.docs.finish('a'*32,'f1',1,{})
        self.store.sync('a'*32);old=self.store.search('a'*32,'obsoletequartz')[0]['id']
        self.page(1,'replacementfeldspar');self.store.sync('a'*32)
        self.assertEqual(self.store.search('a'*32,'obsoletequartz'),[])
        with self.assertRaises(ValueError):self.store.read(old)

    def test_coverage_and_session_selection_are_explicit(self):
        self.page(1,'Test evidence',['ocr_low_confidence']); self.docs.finish('a'*32,'f1',1,{})
        self.store.sync('a'*32)
        self.assertFalse(self.store.status('a'*32)['coverage_complete'])
        self.assertEqual(self.store.resolve(session_id='one'),'a'*32)
        self.docs.register('c'*32,'f2','other.txt','d'*64,'txt')
        self.docs.save('c'*32,'f2',1,{'locator':{'source_path':'other.txt'},'segments':[{'kind':'text','text':'other'}],'assets':[],'gaps':[]})
        self.docs.finish('c'*32,'f2',1,{})
        self.store.sync('c'*32)
        with self.assertRaises(ValueError):self.store.resolve(session_id='two')
        self.store.select('one','a'*32)
        self.assertEqual(self.store.resolve(session_id='one'),'a'*32)
        self.assertEqual(self.store.search('a'*32,'other'),[])

    def test_literal_fts_input_and_full_table_records(self):
        self.page(1,'A literal quoted term searchable.')
        self.docs.finish('a'*32,'f1',1,{})
        self.store.sync('a'*32)
        self.assertIsInstance(self.store.search('a'*32,'" OR * NEAR('),list)

    def test_interrupted_index_resumes_saved_units(self):
        for number in range(1,5):self.page(number,'Evidence '+str(number))
        self.docs.finish('a'*32,'f1',4,{})
        store=self.store
        class Interrupt:
            def check(self):
                with store.db() as db:count=db.execute('SELECT COUNT(*) FROM indexed_units').fetchone()[0]
                if count==2:raise InterruptedError('worker stopped')
        with self.assertRaises(InterruptedError):self.store.sync('a'*32,context=Interrupt())
        saved=[r['id'] for r in self.store.records('a'*32)]
        self.assertEqual(len(saved),2)
        self.store.sync('a'*32)
        self.assertTrue(set(saved).issubset(r['id'] for r in self.store.records('a'*32)))
        self.assertEqual(self.store.status('a'*32)['indexed_units'],4)

    def test_empty_csv_rows_survive_indexing_for_table_validation(self):
        self.docs.save('a'*32,'f1',1,{'locator':{'source_path':'empty.csv'},'segments':[
            {'kind':'table_row','row':1,'cells':['name']},
            {'kind':'table_row','row':2,'cells':['']},
            {'kind':'table_row','row':3,'cells':[]}],'assets':[],'gaps':[]})
        self.docs.finish('a'*32,'f1',1,{})
        self.store.sync('a'*32)
        self.assertEqual(len(list(self.store.records('a'*32))),3)

    def test_manifest_members_prevent_premature_readiness(self):
        cid='a'*32;folder=self.docs.root.parent/'imports'/cid;folder.mkdir(parents=True)
        manifest={'members':[{'path':'book.pdf','sha256':'b'*64},{'path':'second.txt','sha256':'c'*64}],'coverage_notes':[]}
        (folder/'manifest.json').write_text(json.dumps(manifest))
        self.page(1,'Initial source evidence.');self.docs.finish(cid,'f1',1,{})
        self.store.sync(cid);status=self.store.status(cid)
        self.assertFalse(status['coverage_complete']);self.assertFalse(status['extraction_complete'])
        self.assertEqual(status['status'],'building')

    def test_incremental_file_registration_keeps_one_generation(self):
        cid='a'*32
        self.page(1,'First source.');self.docs.finish(cid,'f1',1,{})
        generation=self.store.sync(cid)['generation']
        for i in range(2,6):
            file_id='f'+str(i);self.docs.register(cid,file_id,str(i)+'.txt',str(i)*64,'txt')
            self.docs.save(cid,file_id,1,{'locator':{'source_path':str(i)+'.txt'},'segments':[{'kind':'text','text':'source '+str(i)}],'assets':[],'gaps':[]})
            self.docs.finish(cid,file_id,1,{})
            self.assertEqual(self.store.sync(cid)['generation'],generation)
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM evidence').fetchone()[0],5)

    def test_source_changes_expose_stale_index_before_sync(self):
        cid='a'*32;self.page(1,'Original.');self.docs.finish(cid,'f1',1,{})
        self.store.sync(cid);before=self.store.status(cid)
        evidence=self.store.search(cid,'Original')[0]['id']
        self.page(1,'Replacement.')
        after=self.store.status(cid)
        self.assertFalse(after['files'][0]['index_caught_up'])
        self.assertNotEqual(before['source_revision'],after['source_revision'])
        with self.assertRaises(ValueError):self.store.read(evidence)


if __name__=='__main__':unittest.main()
