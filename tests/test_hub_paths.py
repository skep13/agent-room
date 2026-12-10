import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hub


class ProjectFilePaths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.room = hub.Room(hub.Store(os.path.join(self.tmp.name, "room.db")))

    def test_git_internals_are_refused(self):
        for path in (".git/config", ".GIT/config", "src/.git/hooks/pre-commit", "/.git/HEAD",
                     ".git./config", ".git /config", "a/.git. ./hooks/x", "a/.GIT."):
            with self.subTest(path=path):
                self.assertIsNone(self.room.clean_path(path))

    def test_ordinary_paths_are_kept(self):
        self.assertEqual(self.room.clean_path("src/app.py"), "src/app.py")
        self.assertEqual(self.room.clean_path(".gitignore"), ".gitignore")
        self.assertEqual(self.room.clean_path("docs/.github/notes.md"), "docs/.github/notes.md")


if __name__ == "__main__":
    unittest.main()
