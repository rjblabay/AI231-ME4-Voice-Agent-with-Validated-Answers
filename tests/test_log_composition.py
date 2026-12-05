"""A verified answer must cover the complete requested comparison."""
import unittest
from app.answer_composer import compose


class LogComparisonTests(unittest.TestCase):
    def setUp(self):
        self.question = 'Give me the difference between MLP, CNN, and RNN.'
        self.descriptions = {
            'MLP': 'MLP is a feedforward network of fully connected layers.',
            'CNN': 'CNN uses convolution to learn spatial features.',
            'RNN': 'RNN uses recurrent connections to process sequences.',
        }
        self.evidence = [
            {'id': name, 'collection_id': 'a', 'generation': '1', 'kind': 'text',
             'text': text, 'locator': {'source_path': 'networks.pdf', 'page': 3}, 'data': {}}
            for name, text in self.descriptions.items()
        ]

    def model(self, names):
        def respond(stage, payload, timeout):
            if stage == 'compose':
                return {'claims': [
                    {'text': self.descriptions[name],
                     'supports': [{'evidence_id': name, 'quote': self.descriptions[name]}]}
                    for name in names
                ]}
            return {'relevant': True, 'claims': [True for _ in payload['claims']], 'conflicts': []}
        return respond

    def test_all_three_verified_comparison_parts_reach_answer(self):
        result = compose(self.question, self.evidence, self.model(['MLP', 'CNN', 'RNN']))
        self.assertEqual(result['status'], 'supported', result)
        for name in self.descriptions:
            with self.subTest(name=name):
                self.assertIn(self.descriptions[name], result['answer'])

    def test_expansion_alone_does_not_complete_a_comparison(self):
        self.descriptions['CNN']='CNN is a Convolutional Neural Network.'
        self.evidence[1]['text']=self.descriptions['CNN']
        result=compose(self.question,self.evidence,self.model(['MLP','CNN','RNN']))
        self.assertNotEqual(result['status'],'supported')

    def test_single_subject_is_not_a_complete_three_subject_comparison(self):
        result = compose(self.question, self.evidence, self.model(['MLP']))
        self.assertNotEqual(result['status'], 'supported', result)


if __name__ == '__main__':
    unittest.main()
