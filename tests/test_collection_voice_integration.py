import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from app.collections import Collections
from app.document_pipeline import Documents
from app.collection_voice import handle_collection_turn
from app.grounded_qa import GroundedQA
from app.live_voice import conversation
from app.memory.conversation import ConversationMemory


class Playback:
    async def start(self): return 1
    async def write(self, *args): pass
    async def finish(self, *args): pass
    async def cancel(self, *args): pass


class DocumentVoiceIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.docs = Documents(self.root / 'data/documents')
        self.cid = 'a' * 32
        self.docs.register(self.cid, 'f', 'reference.pdf', 'b' * 64, 'pdf')
        self.docs.save(self.cid, 'f', 1, {
            'locator': {'source_path': 'reference.pdf', 'page': 7},
            'segments': [{'kind': 'text', 'text': 'Gradient clipping limits exploding gradients.'}],
            'assets': [], 'gaps': []})
        self.docs.finish(self.cid, 'f', 1, {})
        self.store = Collections(self.root / 'data/collections', self.docs)
        self.store.sync(self.cid)
        self.memory = ConversationMemory(self.root / 'memory.sqlite3', session_id='source-test')
        self.spoken = []

        async def tool(client, name, arguments):
            if name == 'tts_stream_start':
                self.spoken.append(arguments['text'])
                return {'stream_id': 's'}
            if name == 'tts_stream_next':
                return {'status': 'done'}
            raise AssertionError(name)

        for patcher in (patch('app.live_voice.ROOT', self.root),
                        patch('app.live_voice.tool', tool),
                        patch('app.live_voice.dashboard_event')):
            patcher.start()
            self.addCleanup(patcher.stop)
        route = patch('app.collection_voice.handle_collection_turn', wraps=handle_collection_turn)
        self.route = route.start()
        self.addCleanup(route.stop)

    async def turn(self, text, memory=None):
        await conversation(object(), None, Playback(), None, None, 'v', transcript=text,
                           conversation_memory=memory or self.memory,
                           output_state={'playing': False})
        return self.spoken[-1]

    async def test_source_answer_and_followup_reach_tts_without_model_rewrite(self):
        self.assertIn('reference.pdf', await self.turn('Use the uploaded book'))
        answer = await self.turn('What is gradient clipping?')
        self.assertIn('Gradient clipping limits exploding gradients.', answer)
        self.assertIn('page 7', answer)
        self.assertIn('page 7', await self.turn('What page was that?'))

    async def test_explicit_oneoff_question_keeps_followup_in_document_route(self):
        self.assertIn('page 7', await self.turn('According to the book, what is gradient clipping?'))
        self.assertIn('page 7', await self.turn('What page was that?'))

    async def test_stale_repeat_aliases_revalidate_instead_of_replaying_memory(self):
        generation = self.store.status(self.cid)['generation']
        for alias in ('say that again', 'repeat that', 'repeat your last answer', 'what did you just say'):
            with self.subTest(alias=alias):
                with self.store.db() as db:
                    db.execute('UPDATE collections SET generation=? WHERE id=?', (generation, self.cid))
                self.store.select(self.memory.session_id, self.cid)
                await self.turn('What is gradient clipping?')
                with self.store.db() as db:
                    db.execute('UPDATE collections SET generation=? WHERE id=?', ('stale-generation', self.cid))
                count = self.route.call_count
                answer = await self.turn(alias)
                self.assertNotIn('Gradient clipping', answer)
                self.assertIn('Which source', answer)
                self.assertEqual(self.route.call_count, count + 1)

    async def test_unselected_qa_reference_repeat_still_validates(self):
        result = GroundedQA(self.store).answer('What is gradient clipping?', self.cid,
                                               self.memory.session_id)
        self.memory.append('assistant', result['answer'])
        with self.store.db() as db:
            db.execute('DELETE FROM evidence WHERE collection_id=?', (self.cid,))
        answer = await self.turn('say that again')
        self.assertNotIn('Gradient clipping', answer)
        self.assertIn('Which source', answer)

    async def test_collection_switch_does_not_repeat_previous_collection(self):
        await self.turn('Use the uploaded book')
        await self.turn('What is gradient clipping?')
        self.docs.register('other', 'g', 'other.pdf', 'other-digest', 'pdf')
        self.docs.save('other', 'g', 1, {'locator': {'source_path': 'other.pdf', 'page': 2},
            'segments': [{'kind': 'text', 'text': 'Other evidence belongs to this separate collection.'}],
            'gaps': []})
        self.docs.finish('other', 'g', 1, {})
        self.store.sync('other')
        self.store.select(self.memory.session_id, 'other')
        answer = await self.turn('say that again')
        self.assertNotIn('Gradient clipping', answer)
        self.assertIn('Which source', answer)

    async def test_general_memory_and_personal_name_still_bypass_document_mode(self):
        other = ConversationMemory(self.root / 'memory.sqlite3', session_id='general')
        other.append('assistant', 'A general answer for this session.')
        self.assertEqual(await self.turn('say that again', other), 'A general answer for this session.')
        self.store.select(self.memory.session_id, self.cid)
        self.assertIn('Alex', await self.turn('My name is Alex'))
        self.assertIn('Alex', await self.turn('What is my name?'))

    async def test_repeat_after_personal_answer_uses_provenance_with_book_selected(self):
        await self.turn('Use the uploaded book')
        await self.turn('What is gradient clipping?')
        await self.turn('My name is Alex')
        personal = await self.turn('What is my name?')
        count = self.route.call_count
        # Each turn already has fresh output_state; reopen memory too, so this
        # proves provenance is persisted rather than guessed from response text.
        reopened = ConversationMemory(self.root / 'memory.sqlite3', session_id=self.memory.session_id)
        self.assertEqual(await self.turn('say that again', reopened), personal)
        self.assertEqual(await self.turn('repeat that', reopened), personal)
        self.assertEqual(self.route.call_count, count)

    async def test_table_calculation_cannot_reuse_previous_prose_page(self):
        self.docs.register(self.cid, 'csv', 'values.csv', 'c' * 64, 'csv')
        self.docs.save(self.cid, 'csv', 1, {
            'locator': {'source_path': 'values.csv', 'table': 1},
            'segments': [{'kind': 'table_row', 'row': i, 'cells': row}
                         for i, row in enumerate([['Team', 'Amount'], ['a', '2.5'], ['b', '3.5']], 1)],
            'gaps': []})
        self.docs.finish(self.cid, 'csv', 1, {})
        self.store.sync(self.cid)
        self.store.select(self.memory.session_id, self.cid)
        await self.turn('What is gradient clipping?')
        self.assertIn('6.0', await self.turn('What is the sum of Amount?'))
        answer = await self.turn('What page was that?')
        self.assertIn('Which source', answer)
        self.assertNotIn('page 7', answer)


if __name__ == '__main__':
    unittest.main()
