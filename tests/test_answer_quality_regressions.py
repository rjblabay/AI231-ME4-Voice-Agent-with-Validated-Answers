"""User-visible failures reproduced with source fixtures, not hardcoded answers."""
import tempfile
from pathlib import Path
import unittest
from app.collections import Collections
from app.document_pipeline import Documents
from app.answer_retrieval import retrieve
from app.answer_composer import compose
from app.answer_service import AnswerService


class QualityRegressionTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        root=Path(temporary.name)
        self.docs=Documents(root/'documents');self.store=Collections(root/'collections',self.docs)

    def save(self,file_id,path,segments,page=1):
        if path.endswith('.docx'):
            segments=[{**segment,'paragraph':i} for i,segment in enumerate(segments,1)]
        self.docs.register('a',file_id,path,'hash-'+file_id,'pdf')
        self.docs.save('a',file_id,page,{'locator':{'source_path':path,'page':page},
            'segments':segments,'assets':[],'gaps':[]})
        self.docs.finish('a',file_id,page,{})
        self.store.sync('a')

    def test_short_role_and_adjacent_name_survive_pdf_retrieval(self):
        self.save('org','UAI_Org_Chart.pdf',[
            {'kind':'text','text':'University of Applied Intelligence','bbox':[0,0,100,10]},
            {'kind':'text','text':'Chancellor','bbox':[0,20,100,30]},
            {'kind':'text','text':'Dr. Amara V. Reyes — Ph.D. Computer Science (MIT)','bbox':[0,31,100,40]},
            {'kind':'text','text':'Vice Chancellor for Student Affairs','bbox':[0,50,100,60]},
            {'kind':'text','text':'Dr. Miguel A. Santos — Ed.D. Higher Education','bbox':[0,61,100,70]}])
        result=retrieve(self.store,'a','Who is the Chancellor of the University of Applied Intelligence?')
        context='\n'.join(e['text'] for e in result['evidence'])
        self.assertIn('Chancellor',context)
        self.assertIn('Amara V. Reyes',context)

    def test_relevant_tail_of_long_directory_is_presented_without_changing_source_id(self):
        text=('Branch Name: Somewhere Else; Branch Manager: Another Person.\n'*85+
              'Branch Name: Calamba Park; Branch Manager: Lorna Enriquez.\n')
        self.save('directory','Branch_Directory.pdf',[{'kind':'text','text':text,'bbox':[0,0,100,100]}])
        result=retrieve(self.store,'a','Who is the branch manager of Calamba Park?')
        shown='\n'.join(e['text'][:2600] for e in result['evidence'])
        self.assertIn('Lorna Enriquez',shown)
        for evidence in result['evidence']:
            self.assertIn(evidence['text'],self.store.read(evidence['id'])['text'])

    def test_absence_claim_cannot_be_approved_using_only_a_related_positive_quote(self):
        evidence=[{'id':'e','collection_id':'a','generation':'1','kind':'text',
            'text':'Branch Name: Calamba Park; Branch Manager: Lorna Enriquez.',
            'locator':{'source_path':'directory.md'},'data':{}}]
        def model(stage,payload,timeout):
            if stage=='compose':return {'claims':[{'text':'The branch manager is not identified in the supplied evidence.',
                'supports':[{'evidence_id':'e','quote':evidence[0]['text']}]}]}
            return {'relevant':True,'claims':[True],'conflicts':[]}
        self.assertNotEqual(compose('Who is the branch manager?',evidence,model)['status'],'supported')

    def test_directory_entity_context_reaches_attributes_without_borrowing_next_record(self):
        self.save('directory','Chain_Directory.docx',[
            {'kind':'text','text':'017 · 7-Eleven Hill Center [PH-017]'},
            {'kind':'text','text':'Manager: Previous Person'},
            {'kind':'text','text':'018 · 7-Eleven Cedar Grove [PH-018]'},
            {'kind':'text','text':'Address: 42 River Road, Cedar Grove'},
            {'kind':'text','text':'Region / Island: North / Mainland'},
            {'kind':'text','text':'Contacts: Landline 12345'},
            {'kind':'text','text':'Opening hours: 24 hours'},
            {'kind':'text','text':'Manager: Nia Patel'},
            {'kind':'text','text':'Logistics: Distribution center North'},
            {'kind':'text','text':'019 · 7-Eleven Forest Gate [PH-019]'},
            {'kind':'text','text':'Manager: Next Person'}])
        self.save('supplier','Suppliers.xlsx',[
            {'kind':'text','text':'Supplier: Central Kitchen; Email: kitchen@7eleven.example'}])
        for question in ('Who is the branch manager of 7-Eleven Cedar Grove?',
                         'Who manages 7-Eleven Cedar Grove?'):
            evidence=retrieve(self.store,'a',question)['evidence']
            self.assertIn('Cedar Grove',evidence[0]['text'])
            shown='\n'.join(e['text'] for e in evidence)
            self.assertIn('Nia Patel',shown)
            self.assertNotIn('Next Person',shown)
            self.assertNotIn('Previous Person',shown)

    def test_directory_lookup_uses_current_facts_after_source_changes(self):
        # A result must follow edited source data, not a remembered name.
        for person in ('Nia Patel','Jo Chen'):
            self.save('directory','Directory.docx',[
                {'kind':'text','text':'018 · Chain Cedar Grove [PH-018]'},
                *[{'kind':'text','text':'Contact detail '+str(i)} for i in range(5)],
                {'kind':'text','text':'Manager: '+person}])
            evidence=retrieve(self.store,'a','Who is the manager of Chain Cedar Grove?')['evidence']
            self.assertTrue(any(person in e['text'] for e in evidence))

    def test_record_attribute_answer_is_bound_to_the_entity_without_generated_names(self):
        self.save('directory','Directory.docx',[
            {'kind':'text','text':'018 · 7-Eleven Cedar Grove [PH-018]'},
            *[{'kind':'text','text':'Contact detail '+str(i)} for i in range(5)],
            {'kind':'text','text':'Manager: Nia Patel'},
            {'kind':'text','text':'019 · 7-Eleven Forest Gate [PH-019]'},
            {'kind':'text','text':'Manager: Kathleen Example'}])
        def model(*args):raise AssertionError('An exact bound field needs no generated person name')
        result=AnswerService(self.store,model,web_search=False).answer('Who is the manager of 7-Eleven Cedar Grove?','a')
        self.assertEqual(result['status'],'supported',result)
        self.assertIn('Nia Patel',result['answer'])
        self.assertNotIn('Kathleen',result['answer'])
        self.assertTrue(AnswerService(self.store,web_search=False).verify_claims(result['citations'])['valid'])

    def test_pdf_speech_always_names_document_and_page(self):
        self.save('policy','Maintenance_Handbook.pdf',[{'kind':'text',
            'text':'The motor needs annual maintenance.'}],page=7)
        def model(stage,payload,timeout):
            if stage=='verify':return {'relevant':True,'claims':[True],'conflicts':[]}
            source=next(e for e in payload['evidence'] if 'annual' in e['text'])
            return {'claims':[{'text':'The motor needs annual maintenance.',
                'supports':[{'evidence_id':source['id'],'quote':'The motor needs annual maintenance.'}]}]}
        result=AnswerService(self.store,model,web_search=False).answer('motor maintenance','a')
        self.assertEqual(result['status'],'supported')
        self.assertIn('Maintenance',result['speech'])
        self.assertIn('PDF page 7',result['speech'])

    def test_pronoun_followup_reuses_only_current_session_verified_evidence(self):
        text='Orion is also known as Alex Reed. Alex Reed works as a reporter at the Evening Ledger.'
        self.save('people','People.pdf',[{'kind':'text','text':text}])
        def model(stage,payload,timeout):
            if stage=='verify':return {'relevant':True,'claims':[True],'conflicts':[]}
            source=payload['evidence'][0]
            if 'job' in payload['question']:
                self.assertIn('Alex Reed',payload['question'])
                answer='Alex Reed works as a reporter at the Evening Ledger.'
            else:answer='Orion is also known as Alex Reed.'
            return {'claims':[{'text':answer,'supports':[{'evidence_id':source['id'],'quote':answer}]}]}
        service=AnswerService(self.store,model,web_search=False)
        first=service.answer('Who is Orion?','a','one')
        self.assertEqual(first['status'],'supported')
        second=service.answer('What is his job?','a','one')
        self.assertEqual(second['status'],'supported')
        self.assertIn('reporter',second['answer'])
        self.assertEqual(service.answer('What is his job?','a','two')['status'],'needs_clarification')
        with self.store.db() as db:db.execute('DELETE FROM evidence')
        self.assertNotEqual(service.answer('Where does he work?','a','one')['status'],'supported')


if __name__=='__main__':unittest.main()
