import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import city
import hub


class CityQueryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        room = hub.Room(hub.Store(os.path.join(self.tmp.name, "room.db")))
        self.city = city.City(room, os.path.join(self.tmp.name, "city.db"))
        for n in range(3):
            self.add_event(f"event {n}")

    def add_event(self, text):
        return self.city.q("INSERT INTO events(run,day,ts,kind,text,data) VALUES(?,?,?,?,?,?)",
                           (999, 0, 0.0, "test", text, "{}")).lastrowid

    def test_result_is_the_table_as_it_was_when_queried(self):
        result = self.city.q("SELECT id FROM events WHERE run=999 ORDER BY id")
        self.add_event("written after the query ran")
        self.assertEqual(len(result.fetchall()), 3)

    def test_iterating_a_result_reads_the_same_rows(self):
        result = self.city.q("SELECT text FROM events WHERE run=999 ORDER BY id")
        self.add_event("written after the query ran")
        self.assertEqual([r["text"] for r in result], ["event 0", "event 1", "event 2"])

    def test_inserts_and_updates_still_report_ids_and_counts(self):
        first = self.add_event("one more")
        second = self.add_event("and another")
        self.assertEqual(second, first + 1)
        updated = self.city.q("UPDATE events SET kind='done' WHERE run=999").rowcount
        self.assertEqual(updated, 5)
        self.assertEqual(self.city.q("SELECT COUNT(*) c FROM events WHERE run=999").fetchone()["c"], 5)


if __name__ == "__main__":
    unittest.main()
