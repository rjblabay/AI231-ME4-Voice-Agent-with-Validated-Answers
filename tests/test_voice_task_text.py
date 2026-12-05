import unittest

from app.voice_task_text import spoken_task_text


class VoiceTaskTextTests(unittest.TestCase):
    def test_internal_task_code_is_not_spoken(self):
        text = 'Rens—task ID af623a3cb4e84348921106ce7117b214.'
        self.assertEqual(spoken_task_text(text), 'Rens—your task.')

    def test_preserves_progress_and_source_numbers(self):
        text = 'Task ID: af623a3cb4e84348921106ce7117b214 is running. 12 of 30 files indexed.'
        self.assertEqual(spoken_task_text(text), 'your task is running. 12 of 30 files indexed.')
        self.assertEqual(spoken_task_text('The commit is ' + 'a' * 40), 'The commit is ' + 'a' * 40)

    def test_uuid_job_id_is_not_spoken(self):
        text = 'Job identifier 12345678-1234-1234-1234-123456789abc is queued.'
        self.assertEqual(spoken_task_text(text), 'your task is queued.')

    def test_markdown_quoted_identifier(self):
        self.assertEqual(spoken_task_text('Task ID `af623a3cb4e84348921106ce7117b214` is queued.'),
                         'your task is queued.')
