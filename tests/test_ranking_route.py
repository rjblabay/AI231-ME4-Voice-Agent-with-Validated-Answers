from unittest.mock import patch
import unittest
from tests import test_collection_voice_integration as fixtures
from app.analysis_execution import candidate


class RankingRouteTests(unittest.IsolatedAsyncioTestCase):
    setUp=fixtures.DocumentVoiceIntegrationTests.setUp
    turn=fixtures.DocumentVoiceIntegrationTests.turn
    async def test_rankings_accept_execution_without_confirmation(self):
        self.docs.register(self.cid,'tables','Operations.xlsx','hash','xlsx')
        self.docs.save(self.cid,'tables',1,{'locator':{'source_path':'Operations.xlsx','sheet':'Records'},
            'segments':[{'kind':'table','table':1,'rows':[['Supplier ID','Name','Lead Time (days)'],['S1','North','5']]},
                        {'kind':'table','table':2,'rows':[['Product Name','Unit Price'],['Tea','20']]},
                        {'kind':'table','table':3,'rows':[['Department','Vacancies'],['Sales','2']]}],'gaps':[]})
        self.docs.finish(self.cid,'tables',1,{});self.store.sync(self.cid)
        self.store.select(self.memory.session_id,self.cid)
        with patch('app.analysis_execution.ROOT',self.root):
            from app.task_engine import Tasks
            tasks=Tasks(self.root/'data/tasks/tasks.sqlite3')
            for text in ('Suppliers have the longest lead times.', 'Which products are cheapest?',
                         'Which department has the fewest vacancies?', 'Show the top five suppliers by lead time.'):
                with self.subTest(text=text):
                    before=len(tasks.list())
                    self.assertIn('saved the analysis task',await self.turn(text))
                    self.assertEqual(len(tasks.list()),before+1)
                    self.assertEqual(tasks.current(self.memory.session_id)['payload']['question'],text)

    def test_service_actions_keep_their_routes(self):
        for text in ('Play my most popular Spotify songs','Send the longest report through Telegram',
                     'What is the highest temperature in the weather forecast?'):
            self.assertFalse(candidate(text))

    async def test_unrelated_superlative_keeps_factual_answer_route(self):
        self.store.select(self.memory.session_id,self.cid)
        with patch('app.analysis_execution.AnswerService') as service,patch('app.analysis_execution.request_analysis') as queue:
            service.return_value.answer.return_value={'status':'insufficient_evidence','answer':'Factual route','citations':[]}
            self.assertEqual(await self.turn('Which planet has the longest day?'),'Factual route')
            queue.assert_not_called()
