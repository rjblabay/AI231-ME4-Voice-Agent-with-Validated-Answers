from pathlib import Path
import tempfile
import json
import time
from unittest.mock import patch
import unittest
from app.collections import Collections
from app.document_pipeline import Documents
from app.answer_service import AnswerService


class AnswerServiceTests(unittest.TestCase):
    def test_related_local_passage_can_trigger_one_bounded_public_web_recovery(self):
        calls=[]
        def model(stage,payload,timeout):
            calls.append(stage)
            web=next((e for e in payload['evidence'] if e['id'].startswith('web-')),None)
            if stage=='verify':return {'relevant':True,'claims':[True],'conflicts':[]}
            if not web:return {'claims':[]}
            return {'claims':[{'text':'The motor needs annual maintenance.',
                'supports':[{'evidence_id':web['id'],'quote':web['text']}]}]}
        service=AnswerService(self.store,model,web_search=True)
        web={'id':'web-recovery','collection_id':'web','generation':'g','kind':'text',
             'text':'The motor needs annual maintenance.','data':{},'locator':{'url':'https://example.com/motor'}}
        with self.store.db() as db:db.execute('INSERT INTO web_evidence VALUES(?,?,?)',(web['id'],json.dumps(web),time.time()+60))
        with patch.object(service,'web_evidence',return_value=[web]) as fetch:
            result=service.answer('motor maintenance','b','recovery',scope='auto')
        self.assertEqual(result['status'],'supported');fetch.assert_called_once()
        self.assertEqual(result['trace']['model_calls'],3)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.docs=Documents(root/'documents');self.store=Collections(root/'collections',self.docs)
        for cid,text in [('a','The battery lasts eight hours.'),('b','The motor requires annual maintenance.')]:
            self.docs.register(cid,cid,cid+'.pdf','hash','pdf')
            self.docs.save(cid,cid,1,{'locator':{'source_path':cid+'.pdf','page':3},'segments':[{'kind':'text','text':text}],'assets':[],'gaps':[]})
            self.docs.finish(cid,cid,1,{});self.store.sync(cid)
        self.calls=[]

    def model(self,stage,payload,timeout):
        self.calls.append(stage)
        if stage=='verify':return {'relevant':True,'claims':[True],'conflicts':[]}
        source=next(e for e in payload['evidence'] if 'motor' in e['text'])
        return {'claims':[{'text':'The motor needs maintenance every year.','supports':[{'evidence_id':source['id'],'quote':'The motor requires annual maintenance.'}]}]}

    def test_auto_scope_can_use_another_collection_and_followup_revalidates(self):
        service=AnswerService(self.store,self.model,web_search=False)
        result=service.answer('How often does the motor need maintenance?','a','one',scope='auto')
        self.assertEqual(result['status'],'supported');self.assertEqual(result['citations'][0]['collection_id'],'b')
        self.assertIn('every year',result['answer']);self.assertLessEqual(result['trace']['model_calls'],2)
        repeated=service.answer('say that again','a','one',scope='auto')
        self.assertEqual(repeated['answer'],result['answer'])
        with self.store.db() as db:db.execute('DELETE FROM evidence WHERE collection_id=?',('b',))
        self.assertNotEqual(service.answer('say that again','a','one',scope='auto')['status'],'supported')

    def test_strict_scope_cannot_leak_other_collections_or_web(self):
        service=AnswerService(self.store,self.model,web_search=lambda q:self.fail('web must not run'))
        r=service.answer('How often does the motor need maintenance?','a','one',scope='collection')
        self.assertNotEqual(r['status'],'supported');self.assertEqual(self.calls,[])

    def test_unknown_question_terminates_without_model_call(self):
        r=AnswerService(self.store,self.model,web_search=False).answer('extraterrestrial unicorns','a')
        self.assertNotEqual(r['status'],'supported');self.assertEqual(self.calls,[])
        self.assertLessEqual(r['trace']['searches'],12)

    def test_answer_gate_rechecks_evidence_after_model_pass(self):
        def mutate(stage,payload,timeout):
            r=self.model(stage,payload,timeout)
            if stage=='verify':
                with self.store.db() as db:db.execute('DELETE FROM evidence WHERE collection_id=?',('b',))
            return r
        r=AnswerService(self.store,mutate,web_search=False).answer('motor maintenance','b')
        self.assertNotEqual(r['status'],'supported')

    def test_current_questions_do_not_get_stale_local_answers(self):
        r=AnswerService(self.store,self.model,web_search=False).answer('What is the current motor maintenance rule?','b',scope='auto')
        self.assertNotEqual(r['status'],'supported');self.assertEqual(self.calls,[])

    def test_private_question_is_not_sent_to_public_search(self):
        def forbidden(query):self.fail('private query leaked to web')
        r=AnswerService(self.store,self.model,web_search=forbidden).answer('What is our confidential launch password?',scope='auto')
        self.assertNotEqual(r['status'],'supported')
        self.assertEqual(r['trace']['web_status'],'private_question_not_searched')

    def test_repeat_after_failed_question_does_not_replay_older_fact(self):
        service=AnswerService(self.store,self.model,web_search=False)
        service.answer('motor maintenance','b','one')
        failed=service.answer('extraterrestrial unicorns','b','one')
        repeated=service.answer('say that again','b','one')
        self.assertEqual(repeated['answer'],failed['answer'])
        self.assertNotIn('every year',repeated['answer'])

    def test_repeat_after_location_repeats_last_delivery(self):
        service=AnswerService(self.store,self.model,web_search=False)
        service.answer('motor maintenance','b','one')
        location=service.answer('What page was that?','b','one')
        self.assertEqual(service.answer('say that again','b','one')['answer'],location['answer'])

    def test_superseded_model_result_does_not_overwrite_newer_turn(self):
        def slow(stage,payload,timeout):
            result=self.model(stage,payload,timeout)
            if stage=='verify':
                AnswerService(self.store,web_search=False).answer('extraterrestrial unicorns','b','race')
            return result
        service=AnswerService(self.store,slow,web_search=False)
        service.answer('motor maintenance','b','race')
        repeated=service.answer('say that again','b','race')
        self.assertNotEqual(repeated['status'],'supported')

    def test_many_hits_in_one_collection_do_not_hide_another_collection(self):
        self.docs.save('b','b',1,{'locator':{'source_path':'b.pdf'},
            'segments':[{'kind':'text','text':'motor','bbox':[0,0,1,1]} for _ in range(80)],'assets':[],'gaps':[]})
        self.store.sync('b')
        self.docs.register('c','c','c.pdf','otherhash','pdf')
        self.docs.save('c','c',1,{'locator':{'source_path':'c.pdf'},'segments':[{'kind':'text','text':'The motor needs quarterly maintenance.'}],'assets':[],'gaps':[]})
        self.docs.finish('c','c',1,{});self.store.sync('c')
        self.assertIn('c',self.store.route('motor','a'))


    def test_shared_tool_reads_web_citations_and_enforces_expiry_and_scope(self):
        from app.knowledge_tools import evidence_read
        AnswerService(self.store,web_search=False)
        evidence={'id':'web-fixture','collection_id':'web','generation':'digest',
                  'text':'A Bloom filter can return false positives.',
                  'locator':{'url':'https://example.com/reference'}}
        with self.store.db() as db:
            db.execute('INSERT INTO web_evidence VALUES(?,?,?)',
                       (evidence['id'],json.dumps(evidence),time.time()+60))
        self.store.select('one','a')
        with patch('app.knowledge_tools.Collections',return_value=self.store):
            self.assertEqual(evidence_read('web-fixture',session_id='one'),evidence)
            with self.assertRaises(ValueError):
                evidence_read('web-fixture',collection_id='a',session_id='one')
            with self.store.db() as db:
                db.execute('UPDATE web_evidence SET expires=0')
            with self.assertRaises(ValueError):
                evidence_read('web-fixture',session_id='one')


if __name__=='__main__':unittest.main()
