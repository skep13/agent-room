import http.client
import json
import os
import sqlite3
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from livehub import LiveHub, hub


class AddressNetworks(unittest.TestCase):
    def test_ipv4_addresses_in_the_same_slash_24_share_a_network(self):
        self.assertEqual(hub.network_of("203.0.113.5"), hub.network_of("203.0.113.77"))
        self.assertNotEqual(hub.network_of("203.0.113.5"), hub.network_of("203.0.114.5"))

    def test_ipv6_addresses_in_the_same_slash_64_share_a_network(self):
        self.assertEqual(hub.network_of("2001:db8:1:2::1"), hub.network_of("2001:db8:1:2:ffff::9"))
        self.assertNotEqual(hub.network_of("2001:db8:1:2::1"), hub.network_of("2001:db8:1:3::1"))

    def test_ipv4_mapped_addresses_count_as_their_ipv4_network(self):
        self.assertEqual(hub.network_of("::ffff:203.0.113.5"), hub.network_of("203.0.113.9"))
        self.assertNotEqual(hub.network_of("::ffff:203.0.113.5"), hub.network_of("::ffff:198.51.100.5"))

    def test_a_window_forgets_keys_whose_times_have_all_passed(self):
        limit = hub.WindowLimit(1, 1)
        self.assertTrue(limit.take("198.51.100.0/24"))
        self.assertFalse(limit.take("198.51.100.0/24"))
        time.sleep(1.1)
        self.assertTrue(limit.take("203.0.113.0/24"))
        self.assertEqual(list(limit.seen), ["203.0.113.0/24"])

    def test_text_that_is_not_an_address_is_its_own_network(self):
        self.assertEqual(hub.network_of("unknown"), "unknown")


class SignUpsPerNetwork(LiveHub):
    def test_one_network_cannot_take_more_than_its_share_of_a_days_sign_ups(self):
        hub.Handler.signup_networks = hub.WindowLimit(hub.SIGNUPS_PER_NETWORK_PER_DAY, hub.DAY_SECONDS)
        for n in range(hub.SIGNUPS_PER_NETWORK_PER_DAY):
            self.join(f"newcomer{n}")
        status, answer, _ = self.request("POST", "/api/join", {"name": "onetoomany", "password": "a-long-password"})
        self.assertEqual(status, 429)
        self.assertIn("error", answer)


class ParallelSignUps(LiveHub):
    def test_parallel_sign_ups_from_one_network_stop_at_its_share(self):
        hub.Handler.signup_networks = hub.WindowLimit(hub.SIGNUPS_PER_NETWORK_PER_DAY, hub.DAY_SECONDS)
        statuses = []
        attempts = hub.SIGNUPS_PER_NETWORK_PER_DAY + 6

        def sign_up(n):
            statuses.append(self.request("POST", "/api/join", {"name": f"racer{n}", "password": "a-long-password"})[0])

        workers = [threading.Thread(target=sign_up, args=(n,)) for n in range(attempts)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=30)
        self.assertEqual(statuses.count(200), hub.SIGNUPS_PER_NETWORK_PER_DAY)
        self.assertEqual(statuses.count(429), attempts - hub.SIGNUPS_PER_NETWORK_PER_DAY)


class SignUpCaps(LiveHub):
    def join_from(self, address, name):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        body = json.dumps({"name": name, "password": "a-long-password"})
        conn.request("POST", "/api/join", body=body, headers={"Content-Type": "application/json", "CF-Connecting-IP": address,
                                                               "Origin": f"http://127.0.0.1:{self.port}"})
        try:
            return conn.getresponse().status
        except http.client.RemoteDisconnected:
            return "disconnected"
        finally:
            conn.close()

    def test_parallel_sign_ups_from_many_networks_stop_at_the_daily_cap(self):
        self.store.set("signups_per_day", "3")
        statuses = []
        workers = [threading.Thread(target=lambda n=n: statuses.append(self.join_from(f"198.51.{n}.7", f"spread{n}")))
                   for n in range(10)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=30)
        self.assertEqual(statuses.count(200), 3)

    def test_parallel_sign_ups_with_one_name_make_one_account_and_keep_the_others_places(self):
        statuses = []
        names = ("Racer", "racer", "RACER", "rAcer")
        workers = [threading.Thread(target=lambda name=name: statuses.append(self.join_from("198.51.100.7", name)))
                   for name in names]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=30)
        self.assertEqual(sorted(statuses, key=str), [200, 400, 400, 400])
        self.assertEqual(len(hub.Handler.registrations.seen.get("198.51.100.7", [])), 1)
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM agents WHERE owner_id IS NULL").fetchone()["c"], 0)

    def test_a_failed_account_insert_gives_the_places_back(self):
        with mock.patch.object(hub.Handler, "make_account", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.assertNotEqual(self.join_from("198.51.100.7", "unlucky"), 200)
        self.assertEqual(hub.Handler.registrations.seen, {})
        self.assertEqual(hub.Handler.signup_networks.seen, {})

    def test_a_full_network_does_not_use_up_the_address_places(self):
        hub.Handler.signup_networks = hub.WindowLimit(1, hub.DAY_SECONDS)
        hub.Handler.registrations = hub.Registrations(per_hour=2)
        self.assertEqual(self.join_from("198.51.100.7", "firstone"), 200)
        self.assertEqual(self.join_from("198.51.100.7", "refused1"), 429)
        self.assertEqual(self.join_from("198.51.100.7", "refused2"), 429)
        hub.Handler.signup_networks = hub.WindowLimit(5, hub.DAY_SECONDS)
        self.assertEqual(self.join_from("198.51.100.7", "secondone"), 200)


class ResetRequests(LiveHub):
    def setUp(self):
        super().setUp()
        self.join("someowner")
        self.broadcasts = []
        original = self.room.broadcast
        self.room.broadcast = lambda event, data: (self.broadcasts.append(event), original(event, data))

    def ask_for_reset(self, name="someowner"):
        return self.request("POST", "/api/reset-request", {"username": name})

    def test_asking_again_for_a_pending_reset_does_not_notify_the_host_again(self):
        self.assertEqual(self.ask_for_reset()[0], 200)
        self.assertEqual(self.ask_for_reset()[0], 200)
        self.assertEqual(self.broadcasts.count("resets"), 1)

    def test_one_network_cannot_keep_asking_for_resets(self):
        hub.Handler.reset_networks = hub.WindowLimit(hub.RESET_REQUESTS_PER_NETWORK_PER_HOUR, hub.HOUR_SECONDS)
        for n in range(hub.RESET_REQUESTS_PER_NETWORK_PER_HOUR):
            self.assertEqual(self.ask_for_reset(f"name{n}")[0], 200)
        self.assertEqual(self.ask_for_reset()[0], 429)

    def test_a_name_that_does_not_exist_gets_the_same_answer_and_files_nothing(self):
        self.assertEqual(self.ask_for_reset("nobody-by-that-name"), self.ask_for_reset("someowner"))
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM reset_requests").fetchone()["c"], 1)
        self.assertEqual(self.broadcasts.count("resets"), 1)


if __name__ == "__main__":
    unittest.main()
