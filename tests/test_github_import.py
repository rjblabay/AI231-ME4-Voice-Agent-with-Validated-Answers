import unittest


class GitHubReferenceTests(unittest.TestCase):
    def test_accepts_owner_repository_and_canonical_url(self):
        from app.imports.github import parse_repository_reference

        self.assertEqual(parse_repository_reference("roatienza/Deep-Learning-Experiments"), ("roatienza", "Deep-Learning-Experiments"))
        self.assertEqual(parse_repository_reference("https://github.com/roatienza/Deep-Learning-Experiments.git"), ("roatienza", "Deep-Learning-Experiments"))

    def test_rejects_non_github_and_traversal_references(self):
        from app.imports.github import parse_repository_reference

        for value in ("https://example.com/a/b", "owner/../repo", "git@github.com:owner/repo.git"):
            with self.assertRaises(ValueError):
                parse_repository_reference(value)
