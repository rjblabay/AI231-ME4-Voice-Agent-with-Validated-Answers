import json,tempfile,unittest
from pathlib import Path
from app.analysis_execution import execute_analysis,Snapshots
from app.collections import Collections
from app.document_pipeline import Documents
from app.scalar_math import calculate


class AnalysisExecutionTests(unittest.TestCase):
    def test_real_snapshot_executes_and_saves_exact_result_after_failed_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);docs=Documents(root/'docs');store=Collections(root/'collections',docs)
            docs.register('a','f','Stock.pdf','hash','pdf')
            docs.save('a','f',1,{'locator':{'source_path':'Stock.pdf','page':1},'segments':[{'kind':'table','table':1,
                'rows':[['Quarter 1',None],['Item','Quantity'],['A','2'],['B','3']]}],'gaps':[]})
            docs.finish('a','f',1,{});store.sync('a')
            table=Snapshots(store,'a').catalogue('stock')[0]['id'];calls=iter([
                {'action':'table','query':{'source':table,'aggregates':[{'op':'sum','column':'Missing','as':'Total'}]}},
                {'action':'table','query':{'source':table,'aggregates':[{'op':'sum','column':'Quantity','as':'Total'}]}},
                {'action':'finish'}])
            def model(stage,payload,timeout):
                return {'complete':True,'missing':[]} if stage=='analysis_verify' else next(calls)
            result=execute_analysis('Total stock','a',store,model,directory=root/'out')
            self.assertEqual(result['status'],'supported');self.assertIn('Total: 5',result['answer'])
            self.assertNotIn('rejected',result['answer']);self.assertEqual(len(result['outputs']),2)
            self.assertTrue(Path(result['artifact']).is_file())
            self.assertEqual(json.loads(Path(result['artifact']).read_text())['source_revision'],store.status('a')['source_revision'])

    def test_scalar_math_is_exact_and_rejects_non_arithmetic(self):
        self.assertEqual(calculate('What is 0.1 plus 0.2?')['result'],'0.3')
        self.assertEqual(calculate('Calculate 12 percent of 250')['result'],'30.00')
        self.assertIsNone(calculate('Who is the chancellor?'))
        self.assertIsNone(calculate('1 / 0'))
