import tempfile,unittest
from pathlib import Path
from app.task_engine import Tasks,task_notice
from tests.support.replay import Replay,ranked_result


class ResultConversations(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.replay=Replay(Path(self.temp.name));self.addCleanup(lambda:self.replay.save(self._testMethodName))

    async def test_notice_top_five_details_and_reopen_do_not_create_work(self):
        replay=self.replay;result=ranked_result();tid=replay.seed(result)
        notice=await replay.turn(task_notice(replay.tasks.get(tid)),notification=tid)
        for i in range(1,6):self.assertIn('Product '+str(i),notice)
        for text in ('Can you say the save result for me?','the shortage ranking.','What are the top 5?',
                     'You did not tell me the answer','Tell me the full breakdown.'):
            speech=await replay.turn(text)
            self.assertIn('Product 1',speech)
            self.assertFalse(replay.trace[-1]['general_fallback'])
            self.assertIsNone(replay.trace[-1]['error'])
            self.assertEqual(len(replay.tasks.list()),1)
        reopened=Replay(replay.root,session=replay.session)
        self.assertIn('Product 5',await reopened.turn('What are the top five for my last question?'))
        self.assertEqual(reopened.tasks.current(replay.session)['task_id'],tid)

    async def test_pages_do_not_lose_rows_and_are_session_private(self):
        replay=self.replay;tid=replay.seed(ranked_result(8))
        text=await replay.turn('Read the full breakdown')
        text+=' '+await replay.turn('more')
        text+=' '+await replay.turn('next page')
        for i in range(1,9):self.assertEqual(text.count('Product '+str(i)),1)
        foreign=Replay(replay.root,session='other-session')
        self.assertNotIn('Product 1',await foreign.turn('Read the saved result'))
        self.assertEqual(len(replay.tasks.list()),1)

    async def test_running_failed_and_empty_results_are_explicit(self):
        replay=self.replay;replay.seed(None,state='queued')
        self.assertIn('queued',await replay.turn('Tell me the saved result'))
        empty=ranked_result();empty['outputs'][0]['result'].update(rows=[],matched_rows=0,total_output_rows=0)
        replay.seed(empty,question='Find qualifying products')
        self.assertIn('No rows',await replay.turn('Tell me the full breakdown'))
        self.assertEqual(len(replay.tasks.list()),2)

    async def test_no_task_is_not_a_web_question(self):
        speech=await self.replay.turn('Tell me the full breakdown')
        self.assertIn('No saved',speech)
        self.assertFalse(self.replay.trace[-1]['general_fallback'])

    async def test_previous_completed_result_is_available_while_new_task_is_running(self):
        replay=self.replay;replay.seed(ranked_result(8))
        running=replay.seed(None,state='queued',question='New calculation')
        self.assertIn('Product 1',await replay.turn('Read the last completed result'))
        self.assertIn('Product 4',await replay.turn('more'))
        self.assertEqual(replay.tasks.current(replay.session)['task_id'],running)
        self.assertEqual(len(replay.tasks.list()),2)

    async def test_cancelled_page_replays_only_when_requested_and_notifications_are_private(self):
        from app.result_dialogue import saved_result_turn,acknowledge_page
        replay=self.replay;tid=replay.seed(ranked_result(8))
        interrupted=saved_result_turn('full breakdown',replay.tasks,replay.session,False)
        resumed=saved_result_turn('more',Tasks(replay.tasks.path),replay.session,False)
        self.assertEqual(interrupted['page']['start'],resumed['page']['start'])
        acknowledge_page(replay.tasks,resumed['delivery'])
        following=saved_result_turn('more',replay.tasks,replay.session)
        self.assertEqual(following['page']['start'],3)
        replay.seed(ranked_result(),session='foreign')
        self.assertEqual([j['task_id'] for j in replay.tasks.inbox(session_id=replay.session)],[tid])

    async def test_qualification_and_compound_facts_are_not_cut_at_abbreviations(self):
        result={'outputs':[{'action':'lookup','result':{'status':'supported',
            'answer':'Dr. Grace U. Fuentes holds a Ph.D. in Bioethics and directs the Research Ethics Board.'}},
            {'action':'table','plan':{'query':{'source':'degree'}},'result':{'rows':[
                {'Field':'Total units','Value':'152'}, {'Field':'Capstone','Value':'CAP 301 and CAP 401'},
                {'Field':'Internship hours','Value':'240'}],'total_output_rows':3}}],
            'inputs':{'degree':{'source':'Curriculum.pdf, page 1'}}}
        replay=self.replay;tid=replay.seed(result)
        speech=await replay.turn(task_notice(replay.tasks.get(tid)),notification=tid)
        for value in ('Grace U. Fuentes','Bioethics','Research Ethics Board','152','CAP 301','CAP 401','240'):
            self.assertIn(value,speech)

    async def test_long_requested_rows_reach_tts_without_character_cut(self):
        result=ranked_result()
        for row in result['outputs'][0]['result']['rows']:row['Supplier']='Long supplier name '+('regional distributor '*9)
        replay=self.replay;tid=replay.seed(result)
        speech=await replay.turn(task_notice(replay.tasks.get(tid)),notification=tid)
        self.assertIn('Product 5',speech)
        self.assertTrue(all(len(chunk)<=1000 for chunk in replay.trace[-1]['spoken']))
