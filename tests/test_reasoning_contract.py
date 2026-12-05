import json
import tempfile
import unittest
from pathlib import Path
from app.answer_context import resolve
from app.collections import Collections
from app.document_pipeline import Documents
from app.answer_service import AnswerService
from app.goals import task_question,handle_task_turn
from app.task_engine import Tasks


class ReasoningContractTests(unittest.TestCase):
    def test_demonstrative_workplace_reference_uses_verified_person(self):
        previous={'status':'supported','subject':'Ren Mira','question':'What is his job?',
                  'claims':[{'text':'Ren Mira works as a reporter for a local newspaper.'}]}
        context=resolve('What company is that?',previous)
        self.assertTrue(context['reference']);self.assertTrue(context['reuse'])
        self.assertIn('Ren Mira',context['query'])
        self.assertIn('newspaper',context['query'])

    def test_new_subject_in_current_question_wins_over_history(self):
        prior={'status':'supported','subject':'Dr. Grace Fuentes','question':'Who is Dr. Grace Fuentes?',
               'claims':[{'text':'Dr. Grace Fuentes is a director.'}]}
        question='Who manages Calamba Park, what is its store code and which region is it in?'
        result=resolve(question,prior)
        self.assertEqual(result['query'],question)
        self.assertFalse(result['reuse'])

    def test_local_program_identity_cannot_be_replaced_by_public_web_program(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);docs=Documents(root/'docs');store=Collections(root/'collections',docs)
            docs.register('a','f','Local_Curriculum.pdf','hash','pdf')
            docs.save('a','f',1,{'locator':{'source_path':'Local_Curriculum.pdf','page':1},
                'segments':[{'kind':'text','text':'Bachelor of Science in Applied Intelligence (BSAI). Total units: 152.'}], 'gaps':[]})
            docs.finish('a','f',1,{});store.sync('a');queries=[]
            def search(q):queries.append(q);return []
            def model(stage,payload,timeout):return {'claims':[]}
            result=AnswerService(store,model,web_search=search).answer('What are the BSAI capstone requirements?', 'a',scope='auto')
            self.assertNotEqual(result['status'],'supported');self.assertEqual(queries,[])

    def test_pending_and_result_requests_use_actual_task_records(self):
        with tempfile.TemporaryDirectory() as temp:
            tasks=Tasks(Path(temp)/'tasks.sqlite3')
            job=tasks.create('analysis','Compute stock totals',{},contract={'session_id':'one'})
            tasks.bind('one',job['task_id'])
            self.assertTrue(task_question('Are there any pending tasks on your side?'))
            self.assertIn('queued',handle_task_turn('Are there any pending tasks on your side?',tasks,'one'))
            with tasks.db() as db:
                db.execute('UPDATE tasks SET state=?,result=? WHERE id=?',('completed',json.dumps({'speech':'The total is 42.','verified':True}),job['task_id']))
            self.assertIn('42',handle_task_turn('Can you tell me the results of those tasks?',tasks,'one'))
