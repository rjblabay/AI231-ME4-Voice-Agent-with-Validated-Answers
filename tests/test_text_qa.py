import unittest


class TextQuestionAnsweringTests(unittest.TestCase):
    def test_exact_fact_returns_source_text_and_line_citation(self):
        from app.knowledge.text_qa import TextEvidenceIndex

        index = TextEvidenceIndex.from_text_files(
            {"reports/findings.txt": "Title\nThe approved budget is 42 pesos.\n"}
        )

        answer = index.answer("What is the approved budget?")

        self.assertEqual(answer.status, "supported")
        self.assertEqual(answer.answer_text, "The approved budget is 42 pesos.")
        self.assertEqual(answer.citations, ("reports/findings.txt:2",))
        self.assertEqual(answer.evidence[0].relative_path, "reports/findings.txt")
        self.assertEqual(answer.evidence[0].line_start, 2)

    def test_unmatched_question_abstains_without_inventing_a_citation(self):
        from app.knowledge.text_qa import TextEvidenceIndex

        index = TextEvidenceIndex.from_text_files(
            {"reports/findings.txt": "The approved budget is 42 pesos.\n"}
        )

        answer = index.answer("What is the project deadline?")

        self.assertEqual(answer.status, "insufficient_evidence")
        self.assertEqual(answer.answer_text, "I could not find supporting evidence in the active collection.")
        self.assertEqual(answer.citations, ())
        self.assertEqual(answer.evidence, ())

    def test_path_traversal_is_rejected_during_indexing(self):
        from app.knowledge.text_qa import TextEvidenceIndex

        with self.assertRaises(ValueError):
            TextEvidenceIndex.from_text_files({"../secret.txt": "do not index"})
