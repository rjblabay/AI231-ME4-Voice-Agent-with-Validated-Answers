import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.mcp.task_tools import search_agent_files


class AgentSearchTests(unittest.TestCase):
    def test_search_finds_literal_text_without_following_symlinks(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as outside:
            root = Path(folder)
            (root / "note.txt").write_text("First line\nHello Pi agent\n")
            (Path(outside) / "secret.txt").write_text("Hello Pi secret")
            (root / "linked.txt").symlink_to(Path(outside) / "secret.txt")
            with patch.dict(os.environ, {"ME3_AGENT_DATA": folder}):
                result = search_agent_files("HELLO pi")
            self.assertEqual(result["matches"], [{"file": "note.txt", "line": 2, "text": "Hello Pi agent"}])

    def test_empty_query_is_rejected(self):
        with self.assertRaises(ValueError):
            search_agent_files(" ")
