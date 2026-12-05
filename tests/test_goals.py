from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import goals
from app.task_engine import Tasks, run_one, task_notice
from app.research_sources import public_addresses, Page


class GoalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.tasks = Tasks(self.root / 'tasks.sqlite3')

    def queue(self, text='Research deep learning last week.'):
        return goals.queue_goal(text, self.tasks, today=date(2026, 12, 3))

    def source(self):
        return [{'url': 'https://example.com/research', 'title': 'Training research announcement',
                 'content': 'A new training approach improves learning efficiency.'}]

    def page(self):
        return {'text': 'A new training approach improves learning efficiency. Results were measured on held-out tasks.',
                'published': '2026-11-25'}

    def highlights(self):
        return [{'source_id': 'S1', 'title': 'Training efficiency',
                 'summary': 'The source describes an evaluated approach to more efficient training.',
                 'quote': 'A new training approach improves learning efficiency.'}]

    def test_complete_goal_and_authorization_are_saved_before_acknowledgement(self):
        text = 'Create a public repo called deep learning weekly summarizing everything that happened in deep learning last week.'
        job = self.queue(text)
        self.assertEqual(job['state'], 'queued')
        contract = job['contract']
        self.assertEqual(contract['authorization'], text)
        self.assertEqual(contract['scope']['destination']['repository'], 'deep-learning-weekly')
        self.assertFalse(contract['scope']['destination']['private'])
        self.assertEqual((contract['scope']['start'], contract['scope']['end']), ('2026-11-23', '2026-11-29'))
        self.assertEqual(contract['scope']['max_searches'], 5)
        self.assertEqual(Tasks(self.tasks.path).current('voice')['task_id'], job['task_id'])

    def test_yes_and_status_use_task_state_without_starting_another_task(self):
        job = self.queue()
        for text in ('Yes.', 'Where is it?', 'How was the progress? Hey.'):
            reply = goals.handle_task_turn(text, self.tasks)
            self.assertIn('queued', reply)
            self.assertNotIn('want me', reply.lower())
        self.assertEqual(len(self.tasks.list()), 1)
        self.assertEqual(self.tasks.current('voice')['task_id'], job['task_id'])

    def test_repeated_goal_reuses_running_task(self):
        first = self.queue()
        self.assertEqual(self.queue()['task_id'], first['task_id'])

    def test_relative_date_scopes_are_distinct(self):
        today = date(2026, 12, 3)
        self.assertEqual(goals.date_window('last 7 days', today), (date(2026, 11, 26), date(2026, 12, 2)))
        self.assertEqual(goals.date_window('last month', today), (date(2026, 11, 1), date(2026, 11, 30)))

    def test_retry_partial_preserves_sources_and_prior_artifact(self):
        job = self.queue()
        with patch.object(goals, 'ROOT', self.root), \
             patch.object(goals, 'search_sources', side_effect=lambda q: self.source()) as search, \
             patch.object(goals, 'fetch_source', side_effect=lambda url: self.page()) as fetch:
            with patch.object(goals, 'model_highlights', side_effect=TimeoutError()):
                run_one(self.tasks, {'research_report': goals.research_job})
            old = Path(self.tasks.get(job['task_id'])['result']['artifact'])
            self.tasks.control(job['task_id'], 'resume')
            with patch.object(goals, 'model_highlights', return_value=self.highlights()):
                run_one(self.tasks, {'research_report': goals.research_job})
        self.assertEqual(self.tasks.get(job['task_id'])['state'], 'completed')
        self.assertEqual(search.call_count, 5)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(old.is_file())
        self.assertNotEqual(str(old), self.tasks.get(job['task_id'])['result']['artifact'])

    def test_read_only_research_does_not_authorize_publishing_to_its_source(self):
        job = self.queue('Research GitHub repository owner/source and summarize its design.')
        self.assertIsNone(job['contract']['scope']['destination'])
        target = goals.destination('Research Hugging Face owner/source and publish a report to GitHub owner/destination.')
        self.assertEqual(target['repository'], 'owner/destination')
        self.assertEqual(target['service'], 'github')

    def test_publication_uses_original_scope_without_a_new_yes(self):
        from app import remote_repositories as remote
        text = 'Create a public repo called deep learning weekly summarizing deep learning last week.'
        job = self.queue(text)
        def read(service, action, repo, *args, **kwargs):
            if action == 'info': return {'private': False}
            return {'content': 'Old purpose README', 'revision': 'abc123'}
        with patch.object(goals, 'ROOT', self.root), \
             patch.object(goals, 'search_sources', side_effect=lambda q: self.source()), \
             patch.object(goals, 'fetch_source', side_effect=lambda url: self.page()), \
             patch.object(goals, 'model_highlights', return_value=self.highlights()), \
             patch.object(remote, 'repository_id', return_value='owner/deep-learning-weekly'), \
             patch.object(remote, 'repository_read', side_effect=read), \
             patch.object(remote, 'execute_change', return_value={'status': 'verified', 'revision': 'def123',
                                                                 'url': 'https://github.com/owner/deep-learning-weekly'}) as execute:
            run_one(self.tasks, {'research_report': goals.research_job})
        self.assertEqual(self.tasks.get(job['task_id'])['state'], 'completed')
        payload = execute.call_args.args[0]
        self.assertEqual(payload['operation'], 'write_file')
        self.assertEqual(payload['parameters']['expected_revision'], 'abc123')
        self.assertEqual(self.tasks.get(job['task_id'])['contract']['authorization'], text)

    def test_queries_exclude_destination_and_open_ended_qualifiers(self):
        topic = goals.query_topic('Create a public repo called weekly summarizing everything that happened in deep learning last week.')
        self.assertEqual(topic, 'deep learning')

    def test_normal_questions_do_not_start_research(self):
        for text in ('What is research?', 'I think the research is too broad.', 'Hello.',
                     'Create a public GitHub repository called weekly with a purpose README.'):
            self.assertFalse(goals.goal_request(text), text)
        self.assertTrue(goals.goal_request('Can you research recent training methods?'))

    def test_unbacked_model_promise_is_replaced_with_truth(self):
        reply = goals.ground_reply("I'll research and write it into the repo now.")
        self.assertIn('not been queued', reply)
        self.assertEqual(goals.ground_reply('Paris is the capital of France.'), 'Paris is the capital of France.')

    def test_bounded_research_saves_verified_artifact_and_events(self):
        job = self.queue()
        with patch.object(goals, 'ROOT', self.root), \
             patch.object(goals, 'search_sources', side_effect=lambda q: self.source()) as search, \
             patch.object(goals, 'fetch_source', side_effect=lambda url: self.page()), \
             patch.object(goals, 'model_highlights', return_value=self.highlights()):
            run_one(self.tasks, {'research_report': goals.research_job})
        final = self.tasks.get(job['task_id'])
        self.assertEqual(final['state'], 'completed', final['error'])
        self.assertEqual(search.call_count, 5)
        self.assertTrue(Path(final['result']['artifact']).is_file())
        report = Path(final['result']['artifact']).read_text()
        self.assertIn('https://example.com/research', report)
        self.assertIn('not exhaustive', report)
        self.assertIn('save_report', final['checkpoints'])
        self.assertTrue(any(e['stage'] == 'draft' and e['state'] == 'saved' for e in self.tasks.events(job['task_id'])))

    def test_model_timeout_delivers_explicit_partial_instead_of_losing_work(self):
        job = self.queue()
        with patch.object(goals, 'ROOT', self.root), \
             patch.object(goals, 'search_sources', side_effect=lambda q: self.source()), \
             patch.object(goals, 'fetch_source', side_effect=lambda url: self.page()), \
             patch.object(goals, 'model_highlights', side_effect=TimeoutError('SECRET')):
            run_one(self.tasks, {'research_report': goals.research_job})
        final = self.tasks.get(job['task_id'])
        self.assertEqual(final['state'], 'partial')
        self.assertIn('partial', task_notice(final))
        self.assertTrue(Path(final['result']['artifact']).is_file())
        self.assertNotIn('SECRET', str(self.tasks.events(job['task_id'])))

    def test_pause_resume_reuses_saved_search_and_retains_authorization(self):
        job = self.queue()
        calls = []
        def search(query):
            calls.append(query)
            if len(calls) == 1: self.tasks.control(job['task_id'], 'pause')
            return self.source()
        with patch.object(goals, 'ROOT', self.root), patch.object(goals, 'search_sources', side_effect=search), \
             patch.object(goals, 'fetch_source', side_effect=lambda url: self.page()), \
             patch.object(goals, 'model_highlights', return_value=self.highlights()):
            run_one(self.tasks, {'research_report': goals.research_job})
            self.assertEqual(self.tasks.get(job['task_id'])['state'], 'paused')
            self.tasks.control(job['task_id'], 'resume')
            run_one(self.tasks, {'research_report': goals.research_job})
        self.assertEqual(len(calls), 5)
        self.assertEqual(self.tasks.get(job['task_id'])['state'], 'completed')

    def test_failed_searches_record_actual_failure_without_fabricated_completion(self):
        job = self.queue()
        with patch.object(goals, 'ROOT', self.root), patch.object(goals, 'search_sources', side_effect=TimeoutError('SECRET')):
            run_one(self.tasks, {'research_report': goals.research_job})
        final = self.tasks.get(job['task_id'])
        self.assertEqual(final['state'], 'failed')
        self.assertEqual(final['checkpoints']['search_1']['error'], 'TimeoutError')
        self.assertNotIn('SECRET', str(final))

    def test_fabricated_quotes_and_duplicate_source_claims_are_rejected(self):
        sources = [{'id': 'S1', **self.source()[0], **self.page()}]
        fabricated = [{'source_id': 'S1', 'quote': 'unrelated invented statement', 'summary': 'bad'}]
        self.assertEqual(goals.checked_highlights(fabricated, sources), [])
        self.assertEqual(len(goals.checked_highlights(self.highlights()*2, sources)), 1)

    def test_invalid_deliverable_cannot_be_marked_complete(self):
        job = self.queue()
        run_one(self.tasks, {'research_report': lambda ctx, data: {'text': 'trust me'}})
        self.assertEqual(self.tasks.get(job['task_id'])['state'], 'failed')

    def test_unsafe_evidence_hosts_are_rejected(self):
        for address in ('127.0.0.1', '10.0.0.1', '169.254.169.254', '::1'):
            with patch('socket.getaddrinfo', return_value=[(None, None, None, None, (address, 443))]):
                with self.assertRaises(ValueError): public_addresses('https://example.com/')

    def test_article_date_is_extracted_without_script_execution(self):
        page = Page()
        page.feed('<meta property="article:published_time" content="2026-11-25T08:00:00Z"><script>bad()</script><p>Evidence.</p>')
        self.assertEqual(page.published, '2026-11-25')
        self.assertEqual(page.text, ['Evidence.'])
