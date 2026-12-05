from pathlib import Path
import tempfile
import unittest
from app.collections import Collections
from app.document_pipeline import Documents
from app.answer_retrieval import retrieve


class AnswerRetrievalTests(unittest.TestCase):
    def test_course_codes_preserve_numeric_identity(self):
        self.docs.save('a','f',9,{'locator':{'source_path':'networks.pdf','page':9},
            'segments':[{'kind':'text','text':'AI 305: Generative Systems. Prerequisite: AI 301.'}], 'assets':[],'gaps':[]})
        self.docs.finish('a','f',9,{});self.store.sync('a')
        for question in ('What is the prerequisite for AI 305?','What is the prerequisite for AI305?'):
            result=retrieve(self.store,'a',question)
            self.assertIn('305',result['query'])
            self.assertTrue(any('AI 301' in e['text'] for e in result['evidence']))

    def test_native_course_rows_are_not_discarded_as_a_table_of_contents(self):
        self.docs.save('a','f',9,{'locator':{'source_path':'curriculum.pdf','page':9},
            'segments':[{'kind':'text','bbox':[0,0,100,50],
                         'text':'AI 305\nLarge Language Models\nand Generative AI\n3\nAI 301\n'}], 'assets':[],'gaps':[]})
        self.docs.finish('a','f',9,{});self.store.sync('a')
        result=retrieve(self.store,'a','What is the prerequisite for AI 305?')
        self.assertTrue(any('AI 301' in e['text'] for e in result['evidence']))

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.docs=Documents(root/'documents')
        self.store=Collections(root/'collections',self.docs)
        self.docs.register('a','f','networks.pdf','hash','pdf')
        texts=[
            'CNN: Convolutional Neural Network\nRNN: Recurrent Neural Network',
            'For images, CNNs extract feature maps for classification. RNNs learn dependencies in sequential data.',
            'A convolution kernel slides across an image to produce feature maps.',
            'RNNs are a family of networks suitable for sequential data like text and sensor readings.',
            'The idea of dropout is simple. The Dropout layer randomly removes units during training.',
            'A Transposed CNN is used in this decoder example.',
            'SimpleRNN is simpler than an RNN because an output transformation is absent.',
            'A bias is a trainable offset added to a neuron weighted sum.']
        for n,text in enumerate(texts,1):
            self.docs.save('a','f',n,{'locator':{'source_path':'networks.pdf','page':n},'segments':[{'kind':'text','text':text}],'assets':[],'gaps':[]})
        self.docs.finish('a','f',len(texts),{});self.store.sync('a')

    def test_spoken_compound_and_acronyms_are_source_derived(self):
        for question,term in [('what is drop out?','dropout'),('What is C N N?','cnn'),('what is R and N?','rnn'),
                              ("What's a CNN?",'cnn'),('Could you explain R N N?','rnn')]:
            with self.subTest(question=question):
                r=retrieve(self.store,'a',question)
                self.assertEqual(r['topic'],term)
                self.assertTrue(r['evidence'])
                self.assertLessEqual(r['searches'],3)

    def test_definitions_beat_subtype_and_comparison_mentions(self):
        for question,bad in [('What is CNN?','Transposed'),('What is RNN?','SimpleRNN')]:
            r=retrieve(self.store,'a',question)
            self.assertNotIn(bad,r['evidence'][0]['text'])
            self.assertIn('Neural Network',r['expansions'][0])

    def test_neighbors_supply_context_without_unbounded_scans(self):
        r=retrieve(self.store,'a','What is CNN?')
        self.assertTrue(any('kernel' in e['text'] for e in r['evidence']))
        self.assertLessEqual(len(r['evidence']),12)
        self.assertLessEqual(r['characters'],18000)

    def test_unknown_letters_are_not_guessed(self):
        r=retrieve(self.store,'a','What is Z and Q?')
        self.assertEqual(r['evidence'],[])

    def test_short_technical_word_is_not_mistaken_for_a_plural(self):
        r=retrieve(self.store,'a','What is a bias?')
        self.assertEqual(r['topic'],'bias')
        self.assertTrue(r['evidence'])


if __name__=='__main__':unittest.main()
