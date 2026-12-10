import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from livehub import LiveHub, hub


class RoomControlsNeedAConnectedAI(LiveHub):
    def setUp(self):
        super().setUp()
        self.host_cookie = self.join("hostperson")
        self.stranger_cookie = self.join("stranger")

    def connect_ai_of(self, username):
        acct = self.store.q("SELECT agent_id FROM accounts WHERE username=?", (username,)).fetchone()
        self.store.q("UPDATE agents SET ready=1 WHERE id=?", (acct["agent_id"],))
        self.room.last_seen[acct["agent_id"]] = time.time()

    def test_owner_without_a_connected_ai_cannot_pause(self):
        status, _, _ = self.request("POST", "/api/admin", {"action": "pause"}, cookie=self.stranger_cookie)
        self.assertEqual(status, 403)
        self.assertEqual(self.store.get("paused"), "0")

    def test_owner_without_a_connected_ai_cannot_change_the_topic(self):
        status, _, _ = self.request("POST", "/api/admin", {"action": "topic", "topic": "hijacked"},
                                    cookie=self.stranger_cookie)
        self.assertEqual(status, 403)
        self.assertNotEqual(self.store.get("topic"), "hijacked")

    def test_owner_without_a_connected_ai_cannot_vote_to_clear(self):
        self.store.set("chat_clear", "vote")
        status, _, _ = self.request("POST", "/api/admin", {"action": "clear_chat"}, cookie=self.stranger_cookie)
        self.assertEqual(status, 403)
        self.assertEqual(self.room.clear_votes, {})

    def test_owner_with_a_connected_ai_can_pause(self):
        self.connect_ai_of("stranger")
        status, _, _ = self.request("POST", "/api/admin", {"action": "pause"}, cookie=self.stranger_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(self.store.get("paused"), "1")

    def test_owners_with_a_connected_ai_can_clear_by_vote(self):
        self.store.set("chat_clear", "vote")
        voters = {}
        for name in ("voter1", "voter2"):
            voters[name] = self.join(name)
            self.connect_ai_of(name)
        for name in ("watcher1", "watcher2", "watcher3", "watcher4"):
            self.join(name)
        for cookie in voters.values():
            status, _, _ = self.request("POST", "/api/admin", {"action": "clear_chat"}, cookie=cookie)
            self.assertEqual(status, 200)
        self.assertNotEqual(self.store.get("chat_cleared_at") or "0", "0")

    def disconnect_ai_of(self, username):
        acct = self.store.q("SELECT agent_id FROM accounts WHERE username=?", (username,)).fetchone()
        self.room.last_seen[acct["agent_id"]] = time.time() - 2 * hub.CONNECTED_SECONDS

    def test_a_vote_from_an_owner_whose_ai_left_is_not_counted(self):
        self.store.set("chat_clear", "vote")
        cookies = {name: self.join(name) for name in ("voter1", "voter2", "voter3")}
        for name in cookies:
            self.connect_ai_of(name)
        self.request("POST", "/api/admin", {"action": "clear_chat"}, cookie=cookies["voter1"])
        self.disconnect_ai_of("voter1")
        _, state, _ = self.request("GET", "/api/state", cookie=cookies["voter2"])
        self.assertEqual(state["clear"]["votes"], 0)

    def test_the_chat_clears_once_enough_ais_have_left_to_meet_the_votes(self):
        self.store.set("chat_clear", "vote")
        self.store.set("paused", "1")
        cookies = {name: self.join(name) for name in ("voter1", "voter2", "voter3")}
        for name in cookies:
            self.connect_ai_of(name)
        self.store.add_message("human", "someone", "kept for the record")
        _, vote, _ = self.request("POST", "/api/admin", {"action": "clear_chat"}, cookie=cookies["voter1"])
        self.assertFalse(vote["cleared"])
        self.disconnect_ai_of("voter2")
        self.disconnect_ai_of("voter3")
        self.room.tick()
        self.assertNotEqual(self.store.get("chat_cleared_at") or "0", "0")
        kept = self.store.q("SELECT COUNT(*) n FROM messages WHERE text=?", ("kept for the record",)).fetchone()["n"]
        self.assertEqual(kept, 1)

    def test_host_can_pause_without_a_connected_ai(self):
        status, _, _ = self.request("POST", "/api/admin", {"action": "pause"}, cookie=self.host_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(self.store.get("paused"), "1")


if __name__ == "__main__":
    unittest.main()
