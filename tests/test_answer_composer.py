import unittest
from app.answer_composer import compose


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.evidence=[{'id':'e1','collection_id':'a','generation':'1','kind':'text',
            'text':'CNN: Convolutional Neural Network. CNNs extract feature maps from images.',
            'locator':{'source_path':'networks.pdf','page':3},'data':{}}]
        self.calls=[]

    def model(self,stage,payload,timeout):
        self.calls.append(stage)
        if stage=='compose':return {'claims':[{'text':'CNN stands for convolutional neural network.',
            'supports':[{'evidence_id':'e1','quote':'CNN: Convolutional Neural Network.'}]}]}
        return {'relevant':True,'claims':[True],'conflicts':[]}

    def test_natural_answer_has_exact_support_and_independent_check(self):
        r=compose('What is CNN?',self.evidence,self.model)
        self.assertEqual(r['status'],'supported')
        self.assertIn('CNN stands for',r['answer'])
        self.assertEqual(self.calls,['compose','verify'])
        self.assertEqual(r['citations'][0]['quote'],'CNN: Convolutional Neural Network.')

    def test_unsupported_quote_number_or_failed_support_never_reaches_speech(self):
        for mode in ('quote','number','support','irrelevant'):
            def bad(stage,payload,timeout):
                data=self.model(stage,payload,timeout)
                if stage=='compose' and mode=='quote':data['claims'][0]['supports'][0]['quote']='made up'
                if stage=='compose' and mode=='number':data['claims'][0]['text']='CNN has 900 layers.'
                if stage=='verify' and mode=='support':data['claims']=[False]
                if stage=='verify' and mode=='irrelevant':data['relevant']=False
                return data
            with self.subTest(mode=mode):self.assertNotEqual(compose('What is CNN?',self.evidence,bad)['status'],'supported')

    def test_empty_evidence_no_calls_and_timeout_no_retry_loop(self):
        self.assertNotEqual(compose('question',[],self.model)['status'],'supported')
        self.assertEqual(self.calls,[])
        def timeout(*args):self.calls.append('timeout');raise TimeoutError()
        self.assertNotEqual(compose('question',self.evidence,timeout)['status'],'supported')
        self.assertEqual(self.calls,['timeout'])

    def test_conflict_is_explicit_not_a_definitive_answer(self):
        def conflicting(stage,payload,timeout):
            if stage=='compose':return self.model(stage,payload,timeout)
            return {'relevant':True,'claims':[True],'conflicts':['e1']}
        self.assertEqual(compose('What is CNN?',self.evidence,conflicting)['status'],'conflicting_evidence')

    def test_pdf_linewraps_are_recovered_as_exact_original_quotes(self):
        self.evidence[0]['text']='CNN: Convolutional\nNeural Network. CNNs extract feature maps from images.'
        result=compose('What is CNN?',self.evidence,self.model)
        self.assertEqual(result['status'],'supported')
        self.assertIn('\n',result['citations'][0]['quote'])
        self.assertIn(result['citations'][0]['quote'],self.evidence[0]['text'])

    def test_verbose_model_output_is_bounded_then_checked_not_rejected_wholesale(self):
        def verbose(stage,payload,timeout):
            if stage=='compose':
                claim=self.model(stage,payload,timeout)['claims'][0]
                return {'claims':[dict(claim) for _ in range(4)]}
            self.assertEqual(len(payload['claims']),2)
            return {'relevant':True,'claims':[True,True],'conflicts':[]}
        result=compose('What is CNN?',self.evidence,verbose)
        self.assertEqual(result['status'],'supported')
        self.assertEqual(len(result['claims']),2)

    def test_malformed_model_json_has_accurate_call_count_and_cannot_pass_gate(self):
        result=compose('What is CNN?',self.evidence,lambda *args:[])
        self.assertNotEqual(result['status'],'supported')
        self.assertEqual(result['model_calls'],1)


if __name__=='__main__':unittest.main()
