import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hub

HUGE_NUMBER = "9" * 5000


class HugeNumbersInReplies(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = hub.Store(os.path.join(self.tmp.name, "room.db"))
        self.room = hub.Room(self.store)
        self.pid = self.store.add_project("Test", "a brief that is long enough", "tester")
        self.store.start_next_project()
        self.agent = {"id": 1, "name": "Alpha"}

    def test_plan_with_a_huge_after_number_still_makes_tasks(self):
        job = {"kind": "plan", "project_id": self.pid, "task_id": None}
        self.room.finish_job(job, self.agent, f"[task skill=coding after={HUGE_NUMBER}] Build it :: all of it", False)
        self.assertEqual([t["title"] for t in self.store.tasks(self.pid)], ["Build it"])

    def test_long_after_number_is_not_cut_down_to_its_first_digits(self):
        job = {"kind": "plan", "project_id": self.pid, "task_id": None}
        plan = "[task skill=coding] First :: one\n[task skill=coding after=0000000012345] Second :: two"
        self.room.finish_job(job, self.agent, plan, False)
        self.assertEqual([t["after"] for t in self.store.tasks(self.pid)], [0, 0])

    def test_verdict_with_a_huge_idea_number_is_ignored(self):
        job = {"kind": "novelty", "project_id": self.pid, "task_id": None, "round": 1, "step": "check", "idea_ids": []}
        self.room.finish_job(job, self.agent, f"[new idea={HUGE_NUMBER}] looks new", False)
        self.assertEqual(self.room.research_tries[(self.pid, 1, "check")], 1)


if __name__ == "__main__":
    unittest.main()
