import email.message
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hub


class DroppedWatcherStreams(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.room = hub.Room(hub.Store(os.path.join(self.tmp.name, "room.db")))

    def stalled_stream(self):
        handler = hub.Handler.__new__(hub.Handler)
        handler.room = self.room
        handler.headers = email.message.Message()
        handler.path = "/api/stream"
        handler.requestline = "GET /api/stream HTTP/1.1"
        handler.request_version = "HTTP/1.1"
        handler.command = "GET"
        handler.client_address = ("127.0.0.1", 0)
        gate = threading.Event()
        gate.set()

        class SlowClient:
            def write(self, data):
                gate.wait()
                return len(data)

            def flush(self):
                pass

        handler.wfile = SlowClient()
        return handler, gate

    def wait_for_watcher(self):
        deadline = time.time() + 5
        while not self.room.watchers and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(self.room.watchers), 1)

    def test_stream_ends_when_the_room_drops_its_queue(self):
        handler, gate = self.stalled_stream()
        streaming = threading.Thread(target=handler.stream, daemon=True)
        streaming.start()
        self.wait_for_watcher()
        time.sleep(0.2)
        gate.clear()
        for n in range(600):
            self.room.broadcast("message", {"n": n})
        self.assertEqual(self.room.watchers, [])
        gate.set()
        streaming.join(timeout=5)
        self.assertFalse(streaming.is_alive())


if __name__ == "__main__":
    unittest.main()
