from pathlib import Path
import tempfile
import unittest
from app.collections import Collections
from app.document_pipeline import Documents
from app.collection_voice import handle_collection_turn
from app.grounded_qa import GroundedQA


class CollectionVoiceTests(unittest.TestCase):
    def test_quantity_expansion_selects_unique_qty_column(self):
        docs=self.store.documents;cid='a'*32
        docs.register(cid,'csv','stock.csv','c'*64,'csv')
        docs.save(cid,'csv',1,{'locator':{'source_path':'stock.csv'},'segments':[
            {'kind':'table_row','row':1,'cells':['Product','Total Qty']},
            {'kind':'table_row','row':2,'cells':['a','12']},
            {'kind':'table_row','row':3,'cells':['b','8']}],'gaps':[]})
        docs.finish(cid,'csv',1,{});self.store.sync(cid);self.store.select('one',cid)
        result=handle_collection_turn('Sum of total quantity in table 1','one',self.store)
        self.assertIn('20',result)
        self.assertNotIn('could not',result)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);docs=Documents(root/'documents')
        docs.register('a'*32,'f','reference.pdf','b'*64,'pdf')
        docs.save('a'*32,'f',1,{'locator':{'source_path':'reference.pdf','page':7},
            'segments':[{'kind':'text','text':'Gradient clipping limits exploding gradients.'}], 'assets':[],'gaps':[]})
        docs.finish('a'*32,'f',1,{})
        self.store=Collections(root/'collections',docs);self.store.sync('a'*32)

    def test_selected_document_bypasses_model_and_keeps_citation(self):
        selected=handle_collection_turn('Use the uploaded book','one',self.store)
        self.assertIn('reference.pdf',selected)
        answer=handle_collection_turn('What is gradient clipping?','one',self.store)
        self.assertIn('Gradient clipping',answer)
        self.assertIn('page 7',answer)
        self.assertIsNone(handle_collection_turn('What is gradient clipping?','two',self.store))

    def test_statistical_concept_is_not_mistaken_for_a_table_calculation(self):
        docs=self.store.documents
        docs.save('a'*32,'f',2,{'locator':{'source_path':'reference.pdf','page':8},
            'segments':[{'kind':'text','text':'Mean pooling averages features inside each local window.'}], 'assets':[],'gaps':[]})
        docs.finish('a'*32,'f',2,{});self.store.sync('a'*32);self.store.select('one','a'*32)
        answer=handle_collection_turn('What is mean pooling?','one',self.store)
        self.assertIn('Mean pooling',answer)
        self.assertNotIn('table',answer.lower())

    def test_document_mode_can_be_left_without_affecting_other_sessions(self):
        handle_collection_turn('Use the uploaded book','one',self.store)
        self.assertIn('document',handle_collection_turn('Exit document mode','one',self.store).lower())
        self.assertIsNone(handle_collection_turn('What is the capital of France?','one',self.store))

    def test_source_query_without_selection_and_unknown_query(self):
        answer=handle_collection_turn('According to the book, what is gradient clipping?','one',self.store)
        self.assertIn('page 7',answer)
        answer=handle_collection_turn('According to the book, describe extraterrestrial unicorns.','one',self.store)
        self.assertIn('could not find',answer.lower())

    def test_table_total_uses_every_row_and_records_header_assumption(self):
        docs=self.store.documents;cid='a'*32
        docs.register(cid,'csv','values.csv','c'*64,'csv')
        docs.save(cid,'csv',1,{'locator':{'source_path':'values.csv','table':1},'segments':[
            {'kind':'table_row','row':i,'cells':row} for i,row in enumerate([['Team','Amount'],['a','2.5'],['b','3.5']],1)],'assets':[],'gaps':[]})
        docs.finish(cid,'csv',1,{});self.store.sync(cid)
        self.store.select('one',cid)
        self.assertIn('Amount',handle_collection_turn('List tables','one',self.store))
        result=handle_collection_turn('What is the sum of amount?','one',self.store)
        self.assertIn('6.0',result);self.assertIn('2 rows',result);self.assertIn('header',result.lower())
        result=handle_collection_turn('Sum of amount where Team equals a','one',self.store)
        self.assertIn('2.5',result);self.assertIn('1 rows',result)

    def test_explicit_oneoff_binds_collection_for_followup_in_its_session(self):
        handle_collection_turn('According to the book, what is gradient clipping?', 'one', self.store)
        answer = handle_collection_turn('What page was that?', 'one', self.store)
        self.assertIn('page 7', answer)
        self.assertIsNone(handle_collection_turn('What page was that?', 'two', self.store))

    def test_repeat_aliases_revalidate_evidence_and_current_collection(self):
        self.store.select('one', 'a'*32)
        handle_collection_turn('What is gradient clipping?', 'one', self.store)
        for question in ('say that again', 'repeat that', 'repeat your last answer', 'what did you just say'):
            self.assertIn('Gradient clipping', handle_collection_turn(question, 'one', self.store))
        with self.store.db() as db:
            db.execute('DELETE FROM evidence WHERE collection_id=?', ('a'*32,))
        for question in ('say that again', 'repeat your last answer'):
            answer = handle_collection_turn(question, 'one', self.store)
            self.assertNotIn('Gradient clipping', answer)
            self.assertIn('Which source', answer)

    def test_unselected_api_reference_can_repeat_but_not_leak_sessions(self):
        GroundedQA(self.store).answer('What is gradient clipping?', 'a'*32, 'one')
        self.assertIn('Gradient clipping', handle_collection_turn('say that again', 'one', self.store))
        self.assertIsNone(handle_collection_turn('say that again', 'two', self.store))
        handle_collection_turn('exit document mode', 'one', self.store)
        self.assertIsNone(handle_collection_turn('say that again', 'one', self.store))

    def test_table_responses_clear_prior_prose_references_only_for_asking_session(self):
        self.test_table_total_uses_every_row_and_records_header_assumption()
        self.store.select('two', 'a'*32)
        for session in ('one', 'two'):
            handle_collection_turn('What is gradient clipping?', session, self.store)
        result = handle_collection_turn('What is the sum of Amount?', 'one', self.store)
        self.assertIn('6.0', result)
        for question in ('What page was that?', 'explain that', 'say that again'):
            answer = handle_collection_turn(question, 'one', self.store)
            self.assertIn('Which source', answer)
            self.assertNotIn('page 7', answer)
        self.assertIn('page 7', handle_collection_turn('What page was that?', 'two', self.store))

    def test_ambiguous_explicit_question_does_not_bind_collection(self):
        docs = self.store.documents
        docs.register('other', 'second', 'second.pdf', 'second-digest', 'pdf')
        docs.save('other', 'second', 1, {'locator': {'source_path': 'second.pdf', 'page': 1},
            'segments': [{'kind': 'text', 'text': 'Other facts appear in this source.'}], 'gaps': []})
        docs.finish('other', 'second', 1, {})
        self.store.sync('other')
        answer = handle_collection_turn('According to the book, what is gradient clipping?', 'one', self.store)
        self.assertIn('Choose', answer)
        with self.store.db() as db:
            self.assertIsNone(db.execute('SELECT * FROM collection_sessions WHERE session_id=?', ('one',)).fetchone())


if __name__=='__main__':unittest.main()
