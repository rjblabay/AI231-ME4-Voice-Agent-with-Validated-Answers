import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.live_voice import conversation
from app.memory.conversation import ConversationMemory
from app.task_engine import Tasks


class Playback:
    async def start(self): return 1
    async def write(self, *args): pass
    async def finish(self, *args): pass
    async def cancel(self, *args): pass


class GoalVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_goal_status_and_yes_do_not_depend_on_foreground_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memory = ConversationMemory(root / 'conversation.sqlite3', session_id='test')
            spoken = []
            async def tool(client, name, arguments):
                if name == 'tts_stream_start':
                    spoken.append(arguments['text'])
                    return {'stream_id': 's'}
                if name == 'tts_stream_next': return {'status': 'done'}
                raise AssertionError(name)
            with patch('app.live_voice.ROOT', root), patch('app.live_voice.tool', tool), \
                 patch('app.live_voice.dashboard_event'):
                for text in ('Create a public repo called deep learning weekly summarizing deep learning last week.',
                             'Yes.', 'How was the progress? Hey.'):
                    await conversation(object(), None, Playback(), None, None, 'v', transcript=text,
                                       conversation_memory=memory, output_state={'playing': False})
            tasks = Tasks(root / 'data/tasks/tasks.sqlite3')
            self.assertEqual(len(tasks.list()), 1)
            self.assertIn('saved the research task', spoken[0])
            self.assertTrue(all('queued' in text for text in spoken[1:]))
            self.assertTrue(all('want me' not in text.lower() for text in spoken))

    async def test_interrupting_ack_does_not_remove_accepted_goal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memory = ConversationMemory(root / 'conversation.sqlite3', session_id='test')
            entered = asyncio.Event()
            async def tool(client, name, arguments):
                if name == 'tts_stream_start':
                    entered.set()
                    await asyncio.Event().wait()
                raise AssertionError(name)
            with patch('app.live_voice.ROOT', root), patch('app.live_voice.tool', tool), \
                 patch('app.live_voice.dashboard_event'):
                turn = asyncio.create_task(conversation(object(), None, Playback(), None, None, 'v',
                       transcript='Research training methods and write a report.', conversation_memory=memory))
                await asyncio.wait_for(entered.wait(), timeout=3)
                turn.cancel()
                await asyncio.gather(turn, return_exceptions=True)
            job = Tasks(root / 'data/tasks/tasks.sqlite3').current('test')
            self.assertIsNotNone(job)
            self.assertEqual(job['state'], 'queued')

    async def test_unsupported_action_does_not_become_a_spoken_work_promise(self):
        class Agent:
            async def process_task(self, *args, **kwargs):
                return "I'll start analyzing the dataset now."
        spoken = []
        async def tool(client, name, arguments):
            if name == 'tts_stream_start':
                spoken.append(arguments['text'])
                return {'stream_id': 's'}
            if name == 'tts_stream_next': return {'status': 'done'}
            raise AssertionError(name)
        with patch('app.live_voice.tool', tool), patch('app.live_voice.dashboard_event'):
            await conversation(Agent(), None, Playback(), None, None, 'v',
                               transcript='Start analyzing this dataset.')
        self.assertIn('not been queued', spoken[0])
