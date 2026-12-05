import tempfile
import unittest
from pathlib import Path
from app.collections import Collections
from app.document_pipeline import Documents
from app.answer_service import AnswerService


class PipelineRecoveryTests(unittest.TestCase):
    def test_failed_comparison_is_decomposed_and_each_part_is_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);docs=Documents(root/'docs');store=Collections(root/'collections',docs)
            docs.register('a','f','networks.pdf','hash','pdf')
            sentences={'MLP':'MLP uses fully connected feedforward layers.','CNN':'CNN uses convolution for spatial data.','RNN':'RNN uses recurrent connections for sequences.'}
            docs.save('a','f',1,{'locator':{'source_path':'networks.pdf','page':1},'segments':[{'kind':'text','text':' '.join(sentences.values())}],'gaps':[]})
            docs.finish('a','f',1,{});store.sync('a');questions=[]
            def model(stage,payload,timeout):
                if stage=='verify':return {'relevant':True,'claims':[True]*len(payload['claims']),'conflicts':[]}
                questions.append(payload['question'])
                if 'difference between' in payload['question']:return {'claims':[]}
                name=next(n for n in sentences if n in payload['question'])
                evidence=next(e for e in payload['evidence'] if sentences[name] in e['text'])
                return {'claims':[{'text':sentences[name],'supports':[{'evidence_id':evidence['id'],'quote':sentences[name]}]}]}
            result=AnswerService(store,model,web_search=False).answer('Give me the difference between MLP, CNN, and RNN.','a','recovery','collection')
            self.assertEqual(result['status'],'supported',result)
            for sentence in sentences.values():self.assertIn(sentence,result['answer'])
            self.assertEqual(len(questions),4)
            self.assertTrue(AnswerService(store,web_search=False).verify_claims(result['citations'])['valid'])
