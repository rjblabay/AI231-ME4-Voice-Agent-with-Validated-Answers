"""Mixed conversation regressions: real routing, isolated storage, fake providers."""
import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tests.support.replay import Replay, ranked_result
from app.analysis_execution import candidate
from app.dataset_publish import publication_status, _save
from app.live_voice import telegram_message_request
from app.weather_voice import weather_location


class CapabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_gateway_exposes_existing_api_tools_to_the_model(self):
        from me4_github_mcp import mcp
        names={tool.name for tool in await mcp.list_tools()}
        self.assertTrue({'search','current_weather','spotify_status','telegram_status',
            'propose_spotify_play','propose_spotify_control','propose_telegram_message',
            'read_workspace_file','propose_workspace_change','repository_read'}<=names)
        self.assertNotIn('send_telegram_message',names)

    def test_polite_telegram_preserves_dictation_and_rejects_other_recipient(self):
        self.assertEqual(telegram_message_request('Can you send me a message in Telegram saying hello.'),'hello.')
        self.assertEqual(telegram_message_request('Could you please send me a Telegram message saying Can you help?'),'Can you help?')
        self.assertIsNone(telegram_message_request('Can you send a message to Alice on Telegram saying hello'))
        self.assertIsNone(telegram_message_request('How can you send a message on Telegram?'))

    def test_public_factual_question_does_not_become_table_join(self):
        self.assertFalse(candidate("what's the firm match last theorem"))
        self.assertTrue(candidate('Match products by barcode and compare their unit prices'))
        self.assertEqual(weather_location('Could you check the weather in Calamba Laguna?'),'Calamba,Laguna,PH')

    def test_bare_yes_is_not_an_old_publication_status_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            replay=Replay(tmp)
            _save(replay.tasks,replay.session,{'service':'huggingface','error':'old intent'})
            self.assertIsNone(publication_status('Yes.',replay.tasks,replay.session))

    async def test_tools_after_saved_results_do_not_fall_into_model_or_new_analysis(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'TELEGRAM_ALLOWED_CHAT_IDS':'123'}):
            replay=Replay(tmp);replay.seed(ranked_result())
            replay.handlers={
                'send_telegram_message':lambda args:{'status':'sent','message_id':42},
                'spotify_control':lambda args:{'status':'accepted'},
                'spotify_now_playing':lambda args:{'playing':False,'track':'Track A','artists':['Artist A']},
                'telegram_health':lambda args:{'status':'ok','bot_username':'test_bot'}}
            response=await replay.turn('Can you send me a message in Telegram saying hello.')
            self.assertIn('sent',response.lower())
            response=await replay.turn('Can you play in Spotify?')
            self.assertIn('accepted',response.lower())
            response=await replay.turn('What is playing on Spotify?')
            self.assertIn('Track A',response)
            response=await replay.turn('Check my Telegram connection')
            self.assertIn('test_bot',response)
            for turn in replay.trace:
                self.assertIsNone(turn['error']);self.assertFalse(turn['general_fallback'])
                self.assertEqual(len(turn['tasks']),1)
            self.assertEqual([args['text'] for name,args in replay.calls if name=='send_telegram_message'],['hello.'])
            self.assertEqual([args['action'] for name,args in replay.calls if name=='spotify_control'],['play'])
            replay.save('mixed-capabilities')

    async def test_negative_spotify_request_never_changes_playback(self):
        with tempfile.TemporaryDirectory() as tmp:
            replay=Replay(tmp)
            await replay.turn("Don't play Spotify")
            self.assertFalse(any(name=='spotify_control' for name,args in replay.calls))

    async def test_llm_can_use_registered_proposals_for_other_wording(self):
        from app.mcp.task_server import propose_spotify_control,propose_telegram_message
        class Planner:
            async def process_task(self,prompt,stream_callback,tool_result_callback):
                name,payload=('propose_spotify_control',propose_spotify_control('shuffle_on')) if 'shuffle' in prompt.split('User request: ')[-1] else ('propose_telegram_message',propose_telegram_message('hello'))
                tool_result_callback(name,json.dumps(payload));return 'Proposed.'
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'TELEGRAM_ALLOWED_CHAT_IDS':'123'}):
            replay=Replay(tmp);replay.agent=Planner()
            replay.handlers={'spotify_control':lambda args:{'status':'accepted'},
                             'send_telegram_message':lambda args:{'status':'sent','message_id':1}}
            await replay.turn('Please enable Spotify shuffle')
            await replay.turn('Send hello to my Telegram')
            self.assertEqual([args['action'] for name,args in replay.calls if name=='spotify_control'],['shuffle_on'])
            self.assertEqual([args['text'] for name,args in replay.calls if name=='send_telegram_message'],['hello'])

    async def test_timed_playback_uses_existing_provider_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            replay=Replay(tmp)
            replay.handlers={'spotify_start_timed':lambda args:{'status':'playing','seconds':3}}
            response=await replay.turn('Play Spotify for 3 seconds')
            self.assertIn('accepted',response)


if __name__=='__main__':unittest.main()
