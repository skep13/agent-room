import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hub


class LiveHub(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = hub.Store(os.path.join(self.tmp.name, "room.db"))
        self.store.set("maintenance", "0")
        self.store.set("admin_key_hash", hub.h("admin-key"))
        self.room = hub.Room(self.store)
        hub.Handler.room = self.room
        hub.Handler.registrations = hub.Registrations(per_hour=50)
        hub.Handler.limiter = hub.Limiter()
        hub.Handler.signup_networks = hub.WindowLimit(50, 86400)
        hub.Handler.reset_networks = hub.WindowLimit(50, 3600)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), hub.Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def request(self, method, path, body=None, cookie=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        if cookie:
            headers["Cookie"] = cookie
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, json.loads(payload or b"{}"), resp.getheader("Set-Cookie") or ""

    def join(self, name):
        status, _, cookie = self.request("POST", "/api/join", {"name": name, "password": "a-long-password"})
        self.assertEqual(status, 200)
        return cookie.split(";")[0]
