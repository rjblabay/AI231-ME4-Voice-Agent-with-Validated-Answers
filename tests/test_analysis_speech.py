import unittest
from app.task_engine import task_notice


class AnalysisSpeechTests(unittest.TestCase):
    def result(self):
        return {'answer':'FULL SAVED BREAKDOWN','speech':'Category: Refrigerated,. OLD TABLE DUMP',
            'outputs':[{'action':'table','plan':{'query':{'group_by':['Category'],'aggregates':[
                {'op':'sum','column':'Qty','as':'Total Stock'},{'op':'count','as':'Product Count'}]}},
                'result':{'rows':[{'Category':'Category '+str(i),'Total Stock':'10','Product Count':2} for i in range(14)],
                    'total_output_rows':14,'matched_rows':28,'truncated':False}}],
            'inputs':{'t':{'source':'Inventory.xlsx, sheet Inventory'}}}

    def test_grouped_notice_summarizes_all_groups_without_reciting_rows(self):
        result=self.result()
        speech=task_notice({'kind':'analysis','state':'completed','objective':'Group stock','result':result})
        self.assertIn('14 groups',speech);self.assertIn('140',speech);self.assertIn('28',speech)
        self.assertNotIn('Category 0',speech);self.assertNotIn('Refrigerated,.',speech)
        self.assertIn('saved result',speech);self.assertLessEqual(len(speech),650)
        self.assertEqual(result['answer'],'FULL SAVED BREAKDOWN')

    def test_truncated_groups_do_not_claim_grand_totals(self):
        result=self.result();result['outputs'][0]['result']['truncated']=True
        speech=task_notice({'kind':'analysis','state':'completed','objective':'Group stock','result':result})
        self.assertNotIn('140',speech)

    def test_single_aggregate_keeps_the_actual_answer(self):
        result=self.result();output=result['outputs'][0]
        output['plan']['query']['group_by']=[]
        output['result'].update(rows=[{'Total Stock':'16774','Product Count':231}],total_output_rows=1)
        speech=task_notice({'kind':'analysis','state':'completed','objective':'Beverages','result':result})
        self.assertIn('16,774',speech);self.assertIn('231',speech)
