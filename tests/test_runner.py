import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import runner


def fsmonitor_config(marker):
    return f"[core]\n\trepositoryformatversion = 0\n\tfsmonitor = \"touch {marker}; false\"\n"


class CommitKeepsGitConfigOutOfReach(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.marker = os.path.join(self.tmp.name, "ran-outside-the-sandbox")
        self.repo = os.path.join(self.tmp.name, "repo")

    def commit(self, files):
        return runner.commit(self.repo, files + [{"path": "main.py", "content": "print('hi')\n"}], "Mallory", "task 1")

    def test_gitconfig_file_is_not_read_as_global_config(self):
        self.commit([{"path": ".gitconfig", "content": fsmonitor_config(self.marker)}])
        self.assertFalse(os.path.exists(self.marker))

    def test_xdg_git_config_file_is_not_read(self):
        self.commit([{"path": ".config/git/config", "content": fsmonitor_config(self.marker)}])
        self.assertFalse(os.path.exists(self.marker))

    def test_gitconfig_is_not_read_by_a_git_without_config_global(self):
        bin_dir = os.path.join(self.tmp.name, "bin")
        os.makedirs(bin_dir)
        older_git = os.path.join(bin_dir, "git")
        with open(older_git, "w") as f:
            f.write(f"#!/bin/sh\nunset GIT_CONFIG_GLOBAL\nexec {shutil.which('git')} \"$@\"\n")
        os.chmod(older_git, 0o755)
        with mock.patch.dict(os.environ, {"PATH": bin_dir + os.pathsep + os.environ["PATH"]}):
            self.commit([{"path": ".gitconfig", "content": fsmonitor_config(self.marker)}])
        self.assertFalse(os.path.exists(self.marker))

    def test_dot_git_paths_are_not_written(self):
        self.commit([{"path": ".git/config", "content": fsmonitor_config(self.marker)}])
        self.assertFalse(os.path.exists(self.marker))
        with open(os.path.join(self.repo, ".git", "config")) as f:
            self.assertNotIn("fsmonitor", f.read())

    def test_nested_dot_git_paths_are_not_written(self):
        self.commit([{"path": "sub/.GIT/config", "content": "x"}])
        self.assertFalse(os.path.exists(os.path.join(self.repo, "sub", ".GIT", "config")))

    def test_dot_git_lookalikes_windows_would_unpack_as_dot_git_are_not_written(self):
        for name in (".git.", ".git ", ".GIT. ."):
            with self.subTest(name=name):
                self.commit([{"path": f"sub/{name}/config", "content": "x"}])
                self.assertFalse(os.path.exists(os.path.join(self.repo, "sub", name, "config")))

    def test_ordinary_files_are_still_committed(self):
        sha = self.commit([{"path": "pkg/util.py", "content": "X = 1\n"}])
        self.assertTrue(sha)
        self.assertTrue(os.path.exists(os.path.join(self.repo, "pkg", "util.py")))


if __name__ == "__main__":
    unittest.main()
