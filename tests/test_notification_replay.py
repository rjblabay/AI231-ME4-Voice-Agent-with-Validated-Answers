import asyncio,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from app import live_voice
from app.task_engine import Tasks
from tests.test_goal_voice import Playback


class NotificationReplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_dismissal_stays_silent_until_result_is_requested(self):
        for command in ('stop','hey, stop, stop, stop, stop'):
            with self.subTest(command=command),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);tasks=Tasks(root/'data/tasks/tasks.sqlite3')
                job=tasks.create('analysis','Stock total',{},contract={'session_id':'voice'})
                tasks.bind('voice',job['task_id'])
                with tasks.db() as db:
                    db.execute('UPDATE tasks SET state=?,result=? WHERE id=?',
                        ('completed',json.dumps({'answer':'Total is 42','verified':True}),job['task_id']))
                entered=asyncio.Event();spoken=[];block=True;state={'playing':False}
                async def tool(client,name,arguments):
                    if name=='tts_stream_start':
                        spoken.append(arguments['text'])
                        if block:entered.set();await asyncio.Event().wait()
                        return {'stream_id':'s'}
                    if name=='tts_stream_next':return {'status':'done'}
                    raise AssertionError(name)
                with patch('app.live_voice.ROOT',root),patch('app.live_voice.tool',tool),patch('app.live_voice.dashboard_event'):
                    turn=asyncio.create_task(live_voice.conversation(object(),None,Playback(),None,None,'v',
                        transcript='Analysis complete. Total is 42.',output_state=state,notification=(tasks,job['task_id'])))
                    await asyncio.wait_for(entered.wait(),3)
                    turn.cancel();await asyncio.gather(turn,return_exceptions=True);block=False
                    await live_voice.conversation(object(),None,Playback(),None,None,'v',transcript=command,output_state=state)
                    self.assertEqual(spoken[-1],'Stopped.')
                    self.assertEqual(tasks.inbox(),[])
                    self.assertEqual(Tasks(tasks.path).inbox(),[])  # dismissal survives reopening
                    await live_voice.conversation(object(),None,Playback(),None,None,'v',
                        transcript='Tell me the results of that task',output_state=state)
                    self.assertIn('Total is 42',spoken[-1])
                    self.assertEqual(tasks.inbox(),[])  # explicit reading does not rearm delivery

    async def test_barge_in_dismisses_notice_but_preserves_saved_result_and_next_notice(self):
        with tempfile.TemporaryDirectory() as directory:
            tasks=Tasks(Path(directory)/'tasks.sqlite3')
            jobs=[tasks.create('analysis','Stock total',{}) for _ in range(2)]
            with tasks.db() as db:
                for job in jobs:
                    db.execute('UPDATE tasks SET state=?,result=? WHERE id=?',
                        ('completed',json.dumps({'answer':'Total is 42','verified':True}),job['task_id']))
            entered=asyncio.Event()
            async def tool(client,name,arguments):
                if name=='tts_stream_start':
                    entered.set();await asyncio.Event().wait()
                raise AssertionError(name)
            with patch('app.live_voice.tool',tool),patch('app.live_voice.dashboard_event'):
                turn=asyncio.create_task(live_voice.conversation(object(),None,Playback(),None,None,'v',
                    transcript='Analysis complete. Total is 42.',notification=(tasks,jobs[0]['task_id'])))
                await asyncio.wait_for(entered.wait(),3)
                turn.cancel();await asyncio.gather(turn,return_exceptions=True)
            self.assertEqual([j['task_id'] for j in tasks.inbox()],[jobs[1]['task_id']])
            self.assertEqual(tasks.get(jobs[0]['task_id'])['result']['answer'],'Total is 42')

    async def test_cancel_before_coroutine_starts_also_dismisses_notice(self):
        with tempfile.TemporaryDirectory() as directory:
            tasks=Tasks(Path(directory)/'tasks.sqlite3');job=tasks.create('analysis','Stock total',{})
            with tasks.db() as db:db.execute('UPDATE tasks SET state="completed" WHERE id=?',(job['task_id'],))
            turn=asyncio.create_task(asyncio.sleep(10))
            turn.add_done_callback(lambda task:live_voice.report_task_notification(task,tasks,job['task_id']))
            turn.cancel();await asyncio.gather(turn,return_exceptions=True)
            self.assertEqual(tasks.inbox(),[])

    async def test_delivery_failure_remains_pending(self):
        with tempfile.TemporaryDirectory() as directory:
            tasks=Tasks(Path(directory)/'tasks.sqlite3');job=tasks.create('analysis','Stock total',{})
            with tasks.db() as db:db.execute('UPDATE tasks SET state="completed" WHERE id=?',(job['task_id'],))
            async def fail():raise RuntimeError('TTS unavailable')
            turn=asyncio.create_task(fail());await asyncio.gather(turn,return_exceptions=True)
            live_voice.report_task_notification(turn,tasks,job['task_id'])
            self.assertEqual(len(tasks.inbox()),1)
