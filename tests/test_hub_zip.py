import http.client
import io
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from livehub import LiveHub


class ProjectZip(LiveHub):
    def download_zip(self, pid):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", f"/api/projects/{pid}/zip")
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        self.assertEqual(resp.status, 200)
        return zipfile.ZipFile(io.BytesIO(body))

    def test_git_files_saved_before_the_path_check_stay_out_of_the_zip(self):
        pid = self.store.add_project("Demo", "a brief that is long enough", "tester")
        for path in (".git/config", "src/.git./config", ".git /hooks/post-checkout", "main.py"):
            self.store.save_file(pid, path, "[core]\n\tfsmonitor = \"touch pwned\"\n", "Alpha", 1)
        archive = self.download_zip(pid)
        self.assertEqual(sorted(archive.namelist()), ["demo/PROJECT.md", "demo/main.py"])
        self.assertIn("3 file(s) inside a .git folder were left out", archive.read("demo/PROJECT.md").decode())


if __name__ == "__main__":
    unittest.main()
