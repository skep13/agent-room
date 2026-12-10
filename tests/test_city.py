import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import city
import hub

HUGE_NUMBER = "9" * 5000


class HugeNumbersFromCouncillors(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        room = hub.Room(hub.Store(os.path.join(self.tmp.name, "room.db")))
        self.city = city.City(room, os.path.join(self.tmp.name, "city.db"))

    def test_actions_with_huge_numbers_are_not_valid(self):
        for verb, args in (("build", f"farm {HUGE_NUMBER},3"), ("demolish", f"{HUGE_NUMBER},1"),
                           ("tax", HUGE_NUMBER), ("stockpile", f"food {HUGE_NUMBER}")):
            with self.subTest(verb=verb):
                self.assertIsNone(self.city.parse_action(verb, args))

    def test_ordinary_actions_still_parse(self):
        self.assertEqual(self.city.parse_action("build", "farm 12,9"), {"verb": "build", "t": "farm", "x": 12, "y": 9})
        self.assertEqual(self.city.parse_action("tax", "12"), {"verb": "tax", "n": 12})

    def test_a_vote_with_a_huge_number_counts_the_rest(self):
        proposal = {"n": 1, "yes": [], "no": []}
        self.city.session = {"members": [{"name": "Alpha"}], "proposals": [proposal],
                             "replies": {"Alpha": f"[yes 1, {HUGE_NUMBER}] [no {HUGE_NUMBER}]"}}
        self.city.count_votes()
        self.assertEqual(proposal["yes"], ["Alpha"])


if __name__ == "__main__":
    unittest.main()
