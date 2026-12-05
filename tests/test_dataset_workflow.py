import csv,io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from types import SimpleNamespace
from tests.support.replay import Replay
from app import remote_repositories as remote
from app.task_engine import run_one
from app.goals import ground_reply


def summary():
    rows=[{'Category':'Category '+str(i),'Product Count':i+1,'Total Stock':(i+1)*10} for i in range(14)]
    return {'verified':True,'status':'supported','partial':False,'missing':[],
        'outputs':[{'action':'table','plan':{'query':{'group_by':['Category']}},
                    'result':{'rows':rows,'total_output_rows':14,'truncated':False}}],
        'inputs':{'t':{'source':'Fixture.xlsx, sheet Inventory'}}}


class DatasetWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def test_remote_readback_corruption_is_rejected_and_visibility_is_checked(self):
        from app.dataset_upload import upload_files
        from app.dataset_export import export_result
        for private,corrupt in ((True,False),(False,False),(True,True)):
            with self.subTest(private=private,corrupt=corrupt),tempfile.TemporaryDirectory() as temp:
                files=export_result(summary(),Path(temp)/'export','test-summary')
                api=Mock();api.token='test-only-token'
                api.repo_info.side_effect=[SimpleNamespace(private=private,sha=None),SimpleNamespace(private=private,sha='commit1')]
                api.create_commit.return_value=SimpleNamespace(oid='commit1')
                def download(**kwargs):
                    file=next(f for f in files if f['path']==kwargs['filename'])
                    path=Path(temp)/'remote'/file['path'];path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_text('corrupted' if corrupt else file['content']);return str(path)
                with patch.object(remote,'hf',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
                    if corrupt:
                        with self.assertRaisesRegex(ValueError,'readback'):upload_files('huggingface','owner/test-summary',private,files)
                    else:
                        result=upload_files('huggingface','owner/test-summary',private,files)
                        self.assertTrue(result['verified']);self.assertEqual(len(result['files']),2)
                        self.assertEqual(result['revision'],'commit1')
                self.assertEqual(api.create_commit.call_args.kwargs['repo_type'],'dataset')

    async def test_combined_calculation_export_and_upload_is_one_durable_goal(self):
        from app.collections import Collections
        from app.document_pipeline import Documents
        from app.dataset_publish import dataset_job
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);replay=Replay(root);docs=Documents(root/'data/documents')
            docs.register('c','f','North_Harbor_Inventory.xlsx','hash','xlsx')
            docs.save('c','f',1,{'locator':{'source_path':'North_Harbor_Inventory.xlsx'},'segments':[{'kind':'table','table':1,
                'rows':[['Category','Qty'],['Tea','4']]}],'gaps':[]});docs.finish('c','f',1,{})
            store=Collections(root/'data/collections',docs);store.sync('c');store.select(replay.session,'c')
            api=Mock();api.whoami.return_value={'name':'owner'}
            with patch.object(remote,'hf',return_value=api):
                response=await replay.turn('Calculate North Harbor total stock by category. Save as CSV and upload to Hugging Face as a public data set named category summary.')
            self.assertIn('queued',response);job=replay.tasks.current(replay.session)
            self.assertFalse(job['payload']['private']);self.assertIn('Calculate North Harbor',job['payload']['calculation'])
            def upload(service,repository,private,files):
                return {'verified':True,'status':'verified','url':'https://huggingface.co/datasets/'+repository,'revision':'abc',
                        'files':[{'path':f['path'],'sha256':f['sha256']} for f in files]}
            with patch('app.import_pipeline.ROOT',root),patch('app.analysis_execution.execute_analysis',return_value=summary()) as calculation,patch('app.dataset_publish.upload_files',side_effect=upload):
                run_one(replay.tasks,{'dataset_publish':dataset_job})
            calculation.assert_called_once()
            self.assertEqual(replay.tasks.get(job['task_id'])['state'],'completed')
            self.assertEqual(len(replay.tasks.list()),1)

    async def test_saved_result_upload_queues_csv_in_correct_namespace_and_reads_actual_location(self):
        with tempfile.TemporaryDirectory() as temp:
            replay=Replay(Path(temp));source=replay.seed(summary(),'Group stock by category')
            api=Mock();api.whoami.return_value={'name':'test-owner'}
            with patch.object(remote,'hf',return_value=api):
                answer=await replay.turn('Upload that saved result to my Hugging Face as a private data set named ME 4 inventory summary.')
            self.assertIn('queued',answer)
            job=replay.tasks.current(replay.session)
            self.assertEqual(job['kind'],'dataset_publish')
            self.assertEqual(job['payload']['repository'],'test-owner/me4-inventory-summary')
            self.assertTrue(job['payload']['private']);self.assertEqual(job['payload']['source_task_id'],source)
            from app.dataset_publish import dataset_job
            uploaded=[]
            def upload(service,repository,private,files):
                uploaded.extend(files)
                return {'verified':True,'status':'verified','url':'https://huggingface.co/datasets/'+repository,
                    'revision':'real-readback-sha','files':[{'path':f['path'],'sha256':f['sha256']} for f in files]}
            with patch('app.dataset_publish.upload_files',side_effect=upload),patch('app.import_pipeline.ROOT',Path(temp)):
                run_one(replay.tasks,{'dataset_publish':dataset_job})
            result=replay.tasks.get(job['task_id'])
            self.assertEqual(result['state'],'completed')
            raw=next(f['content'] for f in uploaded if f['path'].endswith('.csv'))
            self.assertEqual(len(list(csv.DictReader(io.StringIO(raw)))),14)
            location=await replay.turn('Where is the dataset?')
            self.assertIn('huggingface.co/datasets/test-owner/me4-inventory-summary',location)
            self.assertEqual(len(replay.tasks.list()),2)
            self.assertFalse(replay.trace[-1]['general_fallback'])

    async def test_failed_hf_preflight_does_not_report_previous_github_success(self):
        with tempfile.TemporaryDirectory() as temp:
            replay=Replay(Path(temp));replay.seed(summary())
            old=replay.tasks.create('repository_change','publish github owner/old',{},contract={'session_id':replay.session})
            with replay.tasks.db() as db:
                db.execute('UPDATE tasks SET state="completed",result=? WHERE id=?',
                    (json.dumps({'status':'verified','url':'https://github.com/owner/old'}),old['task_id']))
            replay.tasks.bind(replay.session,old['task_id'])
            with patch.object(remote,'hf',side_effect=RuntimeError('unavailable')):
                await replay.turn('Upload the saved result to Hugging Face as a private dataset named inventory summary')
            response=await replay.turn('Where is it? I cannot see it in Hugging Face.')
            self.assertIn('not queued',response)
            self.assertNotIn('github.com/owner/old',response)
            self.assertNotIn('complete',response.lower())

    def test_unbacked_completion_claims_are_blocked(self):
        for text in ("I'll queue the dataset now.",'The CSV is saved and the dataset upload is verified.',
                     'Your dataset has been uploaded to Hugging Face.'):
            with self.subTest(text=text):self.assertNotEqual(ground_reply(text),text)

    def test_hf_spoken_names_and_data_set_type_match_authorization(self):
        p={'service':'huggingface','operation':'publish','repository':'owner/me4-inventory-summary',
           'parameters':{'repo_type':'dataset','private':True}}
        self.assertTrue(remote.change_requested('Upload a private data set named ME 4 inventory summary to Hugging Face',p))
