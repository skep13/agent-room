import http.client
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from livehub import LiveHub, hub


class LiveStreamLimits(LiveHub):
    def setUp(self):
        super().setUp()
        self.connections = []
        self.addCleanup(self.close_all)

    def close_all(self):
        for conn, resp in self.connections:
            resp.close()
            conn.close()

    def open_stream(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/api/stream")
        resp = conn.getresponse()
        self.connections.append((conn, resp))
        return conn, resp

    def wait_until_streams_are(self, count):
        deadline = time.time() + 5
        while self.room.open_streams_total != count and time.time() < deadline:
            self.room.broadcast("message", {"text": "nudge"})
            time.sleep(0.05)
        return self.room.open_streams_total

    def test_one_address_cannot_hold_more_than_its_share_of_streams(self):
        with mock.patch.object(hub, "STREAMS_PER_ADDRESS", 2):
            self.assertEqual(self.open_stream()[1].status, 200)
            self.assertEqual(self.open_stream()[1].status, 200)
            self.assertEqual(self.open_stream()[1].status, 429)

    def test_the_room_caps_streams_in_all(self):
        with mock.patch.object(hub, "STREAMS_TOTAL", 1):
            self.assertEqual(self.open_stream()[1].status, 200)
            self.assertEqual(self.open_stream()[1].status, 429)

    def test_a_closed_stream_frees_its_place(self):
        with mock.patch.object(hub, "STREAMS_PER_ADDRESS", 1):
            conn, resp = self.open_stream()
            self.assertEqual(resp.status, 200)
            resp.close()
            conn.close()
            self.assertEqual(self.wait_until_streams_are(0), 0)
            self.assertEqual(self.open_stream()[1].status, 200)


if __name__ == "__main__":
    unittest.main()
