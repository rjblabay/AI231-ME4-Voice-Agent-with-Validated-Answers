import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.live_voice import conversation
from app.memory.conversation import ConversationMemory


class FakePlayback:
    async def start(self):
        return 1

    async def write(self, generation, data):
        pass

    async def finish(self, generation):
        pass

    async def cancel(self, generation):
        pass


class HistoryAgent:
    def __init__(self):
        self.prompts = []

    async def process_task(self, prompt, stream_callback, tool_result_callback):
        self.prompts.append(prompt)
        return "The previous answer was retained."


class ConversationMemoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_task_notification_is_saved_and_acknowledged_after_speech(self):
        from app.task_engine import Tasks, run_one
        with tempfile.TemporaryDirectory() as directory:
            memory = ConversationMemory(Path(directory) / 'conversation.sqlite3')
            tasks = Tasks(Path(directory) / 'tasks.sqlite3')
            job = tasks.create('example', 'Import complete', {})['task_id']
            run_one(tasks, {'example': lambda ctx, data: {'files': 2}})
            async def fake_tool(client, name, arguments):
                if name == 'tts_stream_start':
                    return {'stream_id': 's'}
                if name == 'tts_stream_next':
                    return {'status': 'done'}
                raise AssertionError(name)
            with patch('app.live_voice.dashboard_event'), patch('app.live_voice.tool', fake_tool):
                await conversation(object(), None, FakePlayback(), None, None, 'v',
                                   transcript='Your import is complete.', output_state={'playing': False},
                                   conversation_memory=memory, notification=(tasks, job))
            self.assertEqual(tasks.inbox(), [])
            self.assertEqual([turn.role for turn in memory.recent()], ['assistant'])
            self.assertEqual(memory.last_answer(), 'Your import is complete.')

    async def test_failed_task_speech_remains_in_inbox(self):
        from app.task_engine import Tasks, run_one
        with tempfile.TemporaryDirectory() as directory:
            tasks = Tasks(Path(directory) / 'tasks.sqlite3')
            job = tasks.create('example', 'Import complete', {})['task_id']
            run_one(tasks, {'example': lambda ctx, data: {'files': 2}})
            async def failing_tts(client, name, arguments):
                raise RuntimeError('TTS offline')
            with patch('app.live_voice.dashboard_event'), patch('app.live_voice.tool', failing_tts):
                with self.assertRaises(ExceptionGroup):
                    await conversation(object(), None, FakePlayback(), None, None, 'v',
                                       transcript='Your import is complete.',
                                       notification=(tasks, job))
            self.assertEqual(len(tasks.inbox()), 1)

    async def test_direct_answer_is_available_to_a_later_followup(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = ConversationMemory(Path(directory) / "conversation.sqlite3", session_id="voice")
            agent = HistoryAgent()

            async def fake_tool(client, name, arguments):
                if name == "tts_stream_start":
                    return {"stream_id": "s"}
                if name == "tts_stream_next":
                    return {"status": "done"}
                raise AssertionError(name)

            state = {"playing": False, "tail_until": 0}
            with patch("app.live_voice.dashboard_event"), patch("app.live_voice.tool", fake_tool):
                await conversation(
                    object(), None, FakePlayback(), None, None, "v",
                    transcript="What is my name?", output_state=state,
                    conversation_memory=memory,
                )
                await conversation(
                    agent, None, FakePlayback(), None, None, "v",
                    transcript="How would you spell that?", output_state=state,
                    conversation_memory=memory,
                )

            self.assertIn("User: What is my name?", agent.prompts[0])
            self.assertIn("Assistant: Your name is Demo User.", agent.prompts[0])
            history = memory.recent(limit=10)
            self.assertEqual([turn.role for turn in history], ["user", "assistant", "user", "assistant"])

    async def test_repeat_uses_last_completed_reply_without_model(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = ConversationMemory(Path(directory) / "conversation.sqlite3")
            spoken = []

            async def fake_tool(client, name, arguments):
                if name == "tts_stream_start":
                    spoken.append(arguments["text"])
                    return {"stream_id": "s"}
                if name == "tts_stream_next":
                    return {"status": "done"}
                raise AssertionError(name)

            with patch("app.live_voice.dashboard_event"), patch("app.live_voice.tool", fake_tool):
                for request in ("What's my name?", "Say that again."):
                    await conversation(object(), None, FakePlayback(), None, None, "v",
                                       transcript=request, output_state={"playing": False},
                                       conversation_memory=memory)
            self.assertEqual(spoken, ["Your name is Demo User."] * 2)

    async def test_corrected_name_survives_restart_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conversation.sqlite3"
            memory = ConversationMemory(path)
            spoken = []

            async def fake_tool(client, name, arguments):
                if name == "tts_stream_start":
                    spoken.append(arguments["text"])
                    return {"stream_id": "s"}
                if name == "tts_stream_next":
                    return {"status": "done"}
                raise AssertionError(name)

            with patch("app.live_voice.dashboard_event"), patch("app.live_voice.tool", fake_tool):
                await conversation(object(), None, FakePlayback(), None, None, "v",
                                   transcript="Call me Renz.", output_state={"playing": False},
                                   conversation_memory=memory)
                reopened = ConversationMemory(path)
                await conversation(object(), None, FakePlayback(), None, None, "v",
                                   transcript="What's my name?", output_state={"playing": False},
                                   conversation_memory=reopened)
            self.assertEqual(spoken[-1], "Your name is Renz.")
            reopened.clear()
            self.assertIsNone(reopened.get_fact("preferred_name"))

    def test_history_bounds_sessions_and_deletion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conversation.sqlite3"
            first = ConversationMemory(path, session_id="first")
            second = ConversationMemory(path, session_id="second")
            old = first.append("user", "A very old secret")
            first.append("assistant", "The earlier answer")
            first.append("user", "Now a short follow-up")
            second.append("user", "Different session")
            self.assertNotIn("Different session", first.prompt_context())
            self.assertNotIn("A very old secret", first.prompt_context(limit=2))
            self.assertTrue(first.delete(old))
            self.assertEqual(first.clear(), 2)
            self.assertEqual(first.recent(), ())
            self.assertEqual(len(second.recent()), 1)

    def test_tool_events_and_correction_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conversation.sqlite3"
            memory = ConversationMemory(path)
            turn_id = memory.append("user", "Find the repository")
            memory.record_tool(turn_id, "search_imported_knowledge")
            reopened = ConversationMemory(path)
            self.assertEqual(reopened.tools_for(turn_id), (("search_imported_knowledge", "returned"),))
            self.assertTrue(reopened.correct(turn_id, "Find the previous repository"))
            self.assertEqual(reopened.recent()[0].content, "Find the previous repository")
            self.assertEqual(reopened.clear(), 1)
            self.assertEqual(reopened.tools_for(turn_id), ())

    def test_older_topic_is_retrieved_without_confusing_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conversation.sqlite3"
            memory = ConversationMemory(path)
            memory.append("user", "The orchid experiment used blue markers.")
            memory.append("assistant", "Blue markers were used in the orchid experiment.")
            for index in range(220):
                memory.append("user", f"Question {index} about today's weather")
                memory.append("assistant", f"Weather answer {index}")
            context = memory.relevant_context("What about the orchid experiment?", recent_limit=4)
            self.assertIn("orchid experiment", context)
            self.assertIn("Weather answer 219", context)

    async def test_interrupted_answer_is_recorded_as_partial(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = ConversationMemory(Path(directory) / "conversation.sqlite3")

            async def fake_tool(client, name, arguments):
                if name == "tts_stream_start":
                    return {"stream_id": "s"}
                if name == "tts_stream_next":
                    raise TimeoutError("speaker disconnected")
                if name == "tts_stream_cancel":
                    return {}
                raise AssertionError(name)

            with patch("app.live_voice.dashboard_event"), patch("app.live_voice.tool", fake_tool):
                with self.assertRaises(ExceptionGroup):
                    await conversation(object(), None, FakePlayback(), None, None, "v",
                                       transcript="What is my name?", output_state={"playing": False},
                                       conversation_memory=memory)
            self.assertEqual(memory.recent()[-1].status, "partial")
            self.assertIsNone(memory.last_answer())

    def test_memory_survives_reopening_the_store(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conversation.sqlite3"
            ConversationMemory(path, session_id="voice").append("user", "Remember this.")
            reopened = ConversationMemory(path, session_id="voice")

            self.assertEqual(reopened.recent(limit=10)[0].content, "Remember this.")
