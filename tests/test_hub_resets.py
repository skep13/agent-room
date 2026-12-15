import email.message
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hub

END_OF_TEST = "end of test"


class StreamClosed(BrokenPipeError):
    pass


class CapturingClient:
    def __init__(self):
        self.events = []

    def write(self, data):
        text = data.decode()
        if text.startswith("event: "):
            self.events.append(text.split("\n", 1)[0][len("event: "):])
        if END_OF_TEST in text:
            raise StreamClosed()
        return len(data)

    def flush(self):
        pass


class ResetCountOnTheStream(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = hub.Store(os.path.join(self.tmp.name, "room.db"))
        self.store.set("admin_key_hash", hub.h("admin-key"))
        self.room = hub.Room(self.store)

    def events_seen_by(self, authorization=None):
        handler = hub.Handler.__new__(hub.Handler)
        handler.room = self.room
        handler.headers = email.message.Message()
        if authorization:
            handler.headers["Authorization"] = authorization
        handler.path = "/api/stream"
        handler.requestline = "GET /api/stream HTTP/1.1"
        handler.request_version = "HTTP/1.1"
        handler.command = "GET"
        handler.client_address = ("127.0.0.1", 0)
        client = CapturingClient()
        handler.wfile = client
        streaming = threading.Thread(target=handler.stream, daemon=True)
        streaming.start()
        deadline = time.time() + 5
        while not self.room.watchers and time.time() < deadline:
            time.sleep(0.01)
        self.room.broadcast("resets", {"count": 1})
        self.room.broadcast("message", {"text": END_OF_TEST})
        streaming.join(timeout=5)
        self.assertFalse(streaming.is_alive())
        return client.events

    def test_a_watcher_without_a_key_does_not_get_the_reset_count(self):
        self.assertNotIn("resets", self.events_seen_by())

    def test_the_room_key_holder_still_gets_the_reset_count(self):
        self.assertIn("resets", self.events_seen_by("Bearer admin-key"))


if __name__ == "__main__":
    unittest.main()
