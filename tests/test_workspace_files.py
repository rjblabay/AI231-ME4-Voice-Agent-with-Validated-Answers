import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.mcp.workspace_files import list_workspace, read_workspace_file, propose_workspace_change, execute_workspace_change


class WorkspaceFileTests(unittest.TestCase):
    def test_create_edit_copy_and_recoverable_delete(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HOME": folder, "ME3_FILE_WORKSPACE": folder}):
            root = Path(folder)
            execute_workspace_change(propose_workspace_change("create_folder", "notes"))
            execute_workspace_change(propose_workspace_change("create_file", "notes/a.txt", content="hello world\n"))
            revision = read_workspace_file("notes/a.txt")["sha256"]
            result = execute_workspace_change(propose_workspace_change("edit", "notes/a.txt", content="Pi", old_text="world", expected_sha256=revision))
            self.assertEqual((root / "notes/a.txt").read_text(), "hello Pi\n")
            self.assertEqual(Path(result["backup_path"]).read_text(), "hello world\n")
            execute_workspace_change(propose_workspace_change("copy", "notes/a.txt", destination="notes/copy.txt"))
            with self.assertRaises(FileExistsError):
                execute_workspace_change(propose_workspace_change("copy", "notes/a.txt", destination="notes/copy.txt"))
            revision = read_workspace_file("notes/copy.txt")["sha256"]
            deleted = execute_workspace_change(propose_workspace_change("delete_file", "notes/copy.txt", expected_sha256=revision))
            self.assertFalse((root / "notes/copy.txt").exists())
            self.assertEqual(Path(deleted["trash_path"]).read_text(), "hello Pi\n")

    def test_stale_revision_does_not_modify_file(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HOME": folder, "ME3_FILE_WORKSPACE": folder}):
            path = Path(folder) / "a.txt"
            path.write_text("old")
            revision = read_workspace_file("a.txt")["sha256"]
            path.write_text("new")
            with self.assertRaises(ValueError):
                execute_workspace_change(propose_workspace_change("overwrite", "a.txt", content="bad", expected_sha256=revision))
            self.assertEqual(path.read_text(), "new")

    def test_append_delete_folder_and_safe_move(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HOME": folder, "ME3_FILE_WORKSPACE": folder}):
            root = Path(folder)
            (root / "old").mkdir()
            (root / "old" / "a.txt").write_text("one")
            revision = read_workspace_file("old/a.txt")["sha256"]
            execute_workspace_change(propose_workspace_change("append", "old/a.txt", content=" two", expected_sha256=revision))
            self.assertEqual((root / "old/a.txt").read_text(), "one two")
            if __import__("sys").platform == "linux":
                execute_workspace_change(propose_workspace_change("move", "old", destination="new"))
                self.assertEqual((root / "new/a.txt").read_text(), "one two")
                result = execute_workspace_change(propose_workspace_change("delete_folder", "new"))
                self.assertFalse((root / "new").exists())
                self.assertEqual((Path(result["trash_path"]) / "a.txt").read_text(), "one two")

    def test_nested_symbolic_link_rejected_for_creation(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as outside, patch.dict(os.environ, {"HOME": folder, "ME3_FILE_WORKSPACE": folder}):
            (Path(folder) / "outside").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(OSError):
                execute_workspace_change(propose_workspace_change("create_file", "outside/escape.txt", content="no"))
            self.assertFalse((Path(outside) / "escape.txt").exists())

    def test_delete_non_directory_and_copy_existing_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HOME": folder, "ME3_FILE_WORKSPACE": folder}):
            root = Path(folder)
            (root / "a.txt").write_text("original")
            (root / "b.txt").write_text("keep")
            with self.assertRaises(ValueError):
                execute_workspace_change(propose_workspace_change("delete_folder", "a.txt"))
            with self.assertRaises(FileExistsError):
                execute_workspace_change(propose_workspace_change("copy", "a.txt", destination="b.txt"))
            self.assertEqual((root / "b.txt").read_text(), "keep")

    def test_list_and_paginated_read(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"ME3_AGENT_DATA": folder}):
            root = Path(folder)
            (root / "notes").mkdir()
            (root / "notes" / "example.txt").write_text("one\ntwo\nthree\n")
            self.assertEqual(list_workspace("notes")["entries"], [{"name": "example.txt", "type": "file"}])
            result = read_workspace_file("notes/example.txt", 2, 1)
            self.assertEqual(result["lines"], ["two"])
            self.assertEqual(result["next_line"], 3)

    def test_traversal_hidden_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as outside, patch.dict(os.environ, {"ME3_AGENT_DATA": folder}):
            (Path(outside) / "secret.txt").write_text("secret")
            (Path(folder) / "link").symlink_to(outside, target_is_directory=True)
            for path in ("../secret.txt", ".env", "/etc/passwd", "link/secret.txt"):
                with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                    read_workspace_file(path)
