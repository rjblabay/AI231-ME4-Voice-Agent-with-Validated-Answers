"""Assistant feedback must remain conversational even with a book selected."""
import tempfile
import unittest
from pathlib import Path
from app.collections import Collections
from app.document_pipeline import Documents
from tests.support.replay import Replay


class LogFeedbackVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_feedback_does_not_search_or_queue_selected_book(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            replay = Replay(root)
            docs = Documents(root / 'data/documents')
            store = Collections(root / 'data/collections', docs)
            docs.register('book', 'f', 'reference.pdf', 'hash', 'pdf')
            docs.save('book', 'f', 1, {
                'locator': {'source_path': 'reference.pdf', 'page': 1},
                'segments': [{'kind': 'text', 'text': 'Behavior and pricing policy describe the store.'}],
                'assets': [], 'gaps': []})
            docs.finish('book', 'f', 1, {})
            store.sync('book')
            store.select(replay.session, 'book')
            reply = 'The previous response missed your question. I need to correct how I handle the request.'
            class Agent:
                async def process_task(self, prompt, **kwargs):
                    return reply
            replay.agent = Agent()
            for question in (
                'Why are you giving me bad answers?',
                'What is your behavior and how can we fix that?',
                'So what do you propose to fix that?',
            ):
                with self.subTest(question=question):
                    spoken = await replay.turn(question)
                    self.assertIsNone(replay.trace[-1]['error'])
                    self.assertIn(reply, spoken)
                    self.assertEqual(replay.trace[-1]['tasks'], [])
                    self.assertNotIn('Source excerpt', spoken)


if __name__ == '__main__':
    unittest.main()
