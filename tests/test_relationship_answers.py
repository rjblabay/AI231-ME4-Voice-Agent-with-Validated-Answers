import tempfile
import unittest
from pathlib import Path
from app.collections import Collections
from app.document_pipeline import Documents
from app.answer_service import AnswerService
from tests.support.replay import Replay


def chart(docs,store,rule=True,second='Dr. Lina Park'):
    docs.register('org','f','Organization.pdf','source','pdf')
    blocks=[('Vice Chancellor for Academic Affairs\nDr. Mira J. Vale — Ph.D. Education', [0,10,150,35]),
            ('Vice Chancellor for Finance\nDr. Other Person — M.B.A.',[200,10,350,35]),
            ('Dean, School of Computing\nDr. Alex Reed — Ph.D. Computing',[0,100,150,130]),
            ('Dean, School of Engineering',[200,100,350,115]),
            (second+' — Ph.D. Engineering',[210,116,340,132]),
            ('Department Chair\nDr. Indirect Person',[0,200,150,230])]
    if rule:blocks.insert(2,('Schools report to the Vice Chancellor for Academic Affairs.',[0,70,350,80]))
    docs.save('org','f',1,{'locator':{'source_path':'Organization.pdf','page':1},
        'segments':[{'kind':'text','text':text,'bbox':bbox} for text,bbox in blocks],'assets':[],'gaps':[]})
    docs.finish('org','f',1,{});store.sync('org')


class RelationshipAnswers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.docs=Documents(self.root/'data/documents')
        self.store=Collections(self.root/'data/collections',self.docs)

    def test_explicit_reporting_rule_joins_role_holder_and_all_direct_reports(self):
        chart(self.docs,self.store)
        def no_model(*args):raise AssertionError('No generated reporting relationships')
        service=AnswerService(self.store,no_model,web_search=False)
        for question in ('Who is under Dr. Mira J. Vale?','Who reports to Dr. Mira Vale?'):
            result=service.answer(question,'org','test','collection')
            self.assertEqual(result['status'],'supported',result)
            for name in ('Alex Reed','Lina Park'):self.assertIn(name,result['speech'])
            self.assertNotIn('Other Person',result['speech']);self.assertNotIn('Indirect Person',result['speech'])
            self.assertTrue(service.verify_claims(result['citations'])['valid'])
        chart(self.docs,self.store,second='Dr. Jun Chen')
        result=service.answer('Who reports to Dr. Mira Vale?','org','test','collection')
        self.assertIn('Jun Chen',result['speech']);self.assertNotIn('Lina Park',result['speech'])

    def test_positions_alone_do_not_prove_a_reporting_relationship(self):
        chart(self.docs,self.store,rule=False)
        service=AnswerService(self.store,lambda *args: (_ for _ in ()).throw(AssertionError('No guess')),web_search=False)
        result=service.answer('Who reports to Dr. Mira Vale?','org','test','collection')
        self.assertNotEqual(result['status'],'supported')

    async def test_voice_retry_and_source_reminder_keep_the_relationship_question(self):
        chart(self.docs,self.store);replay=Replay(self.root)
        self.store.select(replay.session,'org')
        for text in ('Who is under Dr. Mira J. Vale?','Just answer it.',
                     'You have the org chart.','But who reports to Dr. Mira J. Vale?'):
            answer=await replay.turn(text)
            for name in ('Alex Reed','Lina Park'):self.assertIn(name,answer,(text,answer))
            self.assertFalse(replay.trace[-1]['general_fallback']);self.assertIsNone(replay.trace[-1]['error'])
        self.assertEqual(replay.tasks.list(),[])
        replay.save('org-relationship-retries')

    def test_native_arrows_answer_honorific_and_fused_initial_requests(self):
        from tests.test_org_chart_graph import OrgChartGraphTests
        from app.org_chart_graph import extract_chart
        drawings,blocks=OrgChartGraphTests().fixture();graph=extract_chart(drawings,blocks)
        self.docs.register('vector','v','Reporting.pdf','pinned','pdf')
        segments=[{'kind':'text',**b} for b in blocks]
        segments.append({'kind':'org_chart','text':'\n'.join(e['text'] for e in graph['edges']),'graph':graph})
        self.docs.save('vector','v',1,{'locator':{'source_path':'Reporting.pdf','page':1},'segments':segments,'assets':[],'gaps':[]})
        self.docs.finish('vector','v',1,{});self.store.sync('vector')
        service=AnswerService(self.store,web_search=False)
        for q in ('Who reports to Doctor Mara V. Hayes?','Who reports to Doctor Maravi Hayes?'):
            result=service.answer(q,'vector','vector-test','collection')
            self.assertEqual(result['status'],'supported',result)
            self.assertEqual(result['verification'],'native_vector_graph')
            self.assertIn('Lina Park',result['speech']);self.assertIn('Alex Reed',result['speech'])
            self.assertTrue(service.verify_claims(result['citations'])['valid'])
