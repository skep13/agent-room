import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from livehub import LiveHub


class BodiesThatAreNotObjects(LiveHub):
    def test_a_json_list_gets_a_400(self):
        for path in ("/api/login", "/api/join", "/api/admin"):
            with self.subTest(path=path):
                status, body, _ = self.request("POST", path, raw=b"[]")
                self.assertEqual(status, 400)
                self.assertEqual(body["error"], "bad json")


if __name__ == "__main__":
    unittest.main()
