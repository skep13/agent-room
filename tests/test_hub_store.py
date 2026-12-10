import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hub


class LockCheckingCursor:
    def __init__(self, cursor, lock, reads):
        self.cursor, self.lock, self.reads = cursor, lock, reads

    def fetchall(self):
        self.reads.append(self.lock.locked())
        return self.cursor.fetchall()

    def fetchone(self):
        self.reads.append(self.lock.locked())
        return self.cursor.fetchone()

    def __iter__(self):
        self.reads.append(self.lock.locked())
        return iter(self.cursor.fetchall())

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class LockCheckingConnection:
    def __init__(self, db, lock, reads):
        self.db, self.lock, self.reads = db, lock, reads

    def execute(self, sql, args=()):
        return LockCheckingCursor(self.db.execute(sql, args), self.lock, self.reads)

    def __getattr__(self, name):
        return getattr(self.db, name)


class StoreQueryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = hub.Store(os.path.join(self.tmp.name, "room.db"))
        for n in range(3):
            self.store.add_message("human", "guest", f"message {n}")

    def test_rows_are_read_while_the_lock_is_held(self):
        reads = []
        self.store.db = LockCheckingConnection(self.store.db, self.store.lock, reads)
        self.store.q("SELECT id FROM messages ORDER BY id").fetchall()
        self.store.q("SELECT id FROM messages ORDER BY id").fetchone()
        list(self.store.q("SELECT id FROM messages ORDER BY id"))
        self.assertTrue(reads)
        self.assertTrue(all(reads), f"rows read without the lock: {reads}")

    def test_result_is_the_table_as_it_was_when_queried(self):
        result = self.store.q("SELECT id FROM messages ORDER BY id")
        self.store.add_message("human", "guest", "written after the query ran")
        self.assertEqual(len(result.fetchall()), 3)

    def test_inserts_and_deletes_still_report_ids_and_counts(self):
        first = self.store.add_message("human", "guest", "one more")
        second = self.store.add_message("human", "guest", "and another")
        self.assertEqual(second["id"], first["id"] + 1)
        deleted = self.store.q("DELETE FROM messages WHERE author=?", ("guest",)).rowcount
        self.assertEqual(deleted, 5)
        self.assertIsNone(self.store.q("SELECT id FROM messages").fetchone())


if __name__ == "__main__":
    unittest.main()
