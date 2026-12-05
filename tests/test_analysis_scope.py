import tempfile,unittest
from pathlib import Path
from app.collections import Collections
from app.document_pipeline import Documents
from app.analysis_execution import execute_analysis


class AnalysisScopeTests(unittest.TestCase):
    def test_every_group_is_saved_even_when_only_top_group_is_returned(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);docs=Documents(root/'docs');store=Collections(root/'collections',docs)
            docs.register('c','a','North_Harbor_Inventory.xlsx','hash','xlsx')
            docs.save('c','a',1,{'locator':{'source_path':'North_Harbor_Inventory.xlsx'},'segments':[{'kind':'table','table':1,
                'rows':[['Category','Qty'],['Tea','3'],['Food','8']]}],'gaps':[]})
            docs.finish('c','a',1,{});store.sync('c');calls=[]
            def model(stage,payload,timeout):
                if stage=='analysis_verify':return {'complete':True,'missing':[]}
                calls.append(1)
                if len(calls)>1:return {'action':'finish'}
                return {'action':'table','query':{'source':'a:unit:1:table:1','group_by':['Category'],
                    'aggregates':[{'op':'sum','column':'Qty','as':'Quantity'}],
                    'order_by':[{'column':'Quantity','direction':'desc'}],'limit':1}}
            result=execute_analysis('Total quantities for every North Harbor category and the top one','c',store,model,directory=root/'out')
            calculated=result['outputs'][0]['result']
            self.assertEqual(len(calculated['rows']),1);self.assertEqual(len(calculated['all_rows']),2)
            self.assertEqual(len([u for u in result['canonical_result']['units'] if u['kind']=='row']),2)

    def test_filename_suffixes_do_not_change_source_identity_or_primary_order(self):
        from app.analysis_scope import bind_request
        status={'source_revision':'r','files':[
            {'file_id':'n','kind':'xlsx','path':'North_Harbor_Inventory.xlsx'},
            {'file_id':'s','kind':'xlsx','path':'South_Grove_Inventory_v2_no_circular_refs.xlsx'}]}
        request=bind_request('Identify South Grove, then compare with North Harbor',status)
        self.assertEqual(request.source_entities,('south grove','north harbor'))
        self.assertEqual(set(request.file_ids),{'s','n'})

    def test_changed_source_data_changes_calculation_and_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);docs=Documents(root/'docs');store=Collections(root/'collections',docs)
            def calculate(qty,version):
                docs.register('c','a','North_Harbor_Inventory.xlsx',version,'xlsx')
                docs.save('c','a',1,{'locator':{'source_path':'North_Harbor_Inventory.xlsx'},
                    'segments':[{'kind':'table','table':1,'rows':[['Qty','Cost'],[qty,'2']]}],'gaps':[]})
                docs.finish('c','a',1,{});store.sync('c');calls=[]
                def model(stage,payload,timeout):
                    if stage=='analysis_verify':return {'complete':True,'missing':[]}
                    calls.append(1)
                    if len(calls)>1:return {'action':'finish'}
                    return {'action':'table','query':{'source':'a:unit:1:table:1','derive':[{'name':'Value',
                        'expr':{'op':'mul','args':[{'col':'Qty'},{'col':'Cost'}]}}],
                        'aggregates':[{'op':'sum','column':'Value','as':'Value'}]}}
                return execute_analysis('Calculate North Harbor quantity multiplied by cost','c',store,model,directory=root/version)
            first=calculate('3','first');second=calculate('9','second')
            self.assertEqual(first['outputs'][0]['result']['rows'][0]['Value'],'6')
            self.assertEqual(second['outputs'][0]['result']['rows'][0]['Value'],'18')
            self.assertNotEqual(first['source_revision'],second['source_revision'])

    def test_explicit_operations_cannot_be_replaced_by_precomputed_summaries(self):
        from app.analysis_scope import check_explicit_arithmetic
        check_explicit_arithmetic('Which four suppliers have the longest lead times?',{'order_by':[{'column':'Lead Time','direction':'desc'}]})
        with self.assertRaises(ValueError):check_explicit_arithmetic('Use quantity multiplied by unit cost',{'aggregates':[{'op':'sum','column':'Stock Value'}]})
        check_explicit_arithmetic('Use quantity multiplied by unit cost',{'derive':[{'name':'Value','expr':{'op':'mul','args':[{'col':'Qty'},{'col':'Cost'}]}}]})

    def test_named_store_cannot_use_other_workbook_and_aggregate_values_survive(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);docs=Documents(root/'docs');store=Collections(root/'collections',docs)
            for fid,name,price in [('a','North_Harbor_Inventory.xlsx','20'),('b','South_Grove_Inventory.xlsx','90')]:
                docs.register('c',fid,name,'hash-'+fid,'xlsx')
                docs.save('c',fid,1,{'locator':{'source_path':name,'sheet':'Inventory'},'segments':[{'kind':'table','table':1,
                    'rows':[['Product','Category','Unit Price','Status'],[name,'Food',price,'Reorder']]}],'gaps':[]})
                docs.finish('c',fid,1,{})
            store.sync('c');attempts=[]
            def model(stage,payload,timeout):
                if stage=='analysis_verify':
                    self.assertIn('plan',payload['outputs'][-1])
                    return {'complete':True,'missing':[]}
                attempts.append(payload)
                if len(attempts)==1:
                    return {'action':'table','query':{'source':'b:unit:1:table:1'}}
                if len(attempts)==2:
                    return {'action':'table','query':{'source':'a:unit:1:table:1',
                        'filters':[{'column':'Status','op':'eq','value':'Reorder'}]}}
                if len(attempts)==3:
                    return {'action':'table','query':{'source':'a:unit:1:table:1','group_by':['Category'],
                        'aggregates':[{'op':'sum','column':'Unit Price','as':'Value'}],'columns':['Category']}}
                return {'action':'finish'}
            result=execute_analysis('Calculate North Harbor unit price totals by category','c',store,model,directory=root/'out')
            self.assertEqual(result['outputs'][0]['result']['status'],'error')
            self.assertEqual(result['outputs'][1]['result']['status'],'error')
            self.assertIn('20',result['answer']);self.assertNotIn('90',result['answer'])
            self.assertIn('20',result['speech'])
            self.assertTrue(all('South_Grove' not in t['source'] for t in attempts[0]['tables']))
