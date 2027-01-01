"""Helpers shared across the package."""
import threading
import time
import unittest
from unittest import mock

from tests import support
from seek import company
from seek.util import as_done


class AsDone(unittest.TestCase):
    def test_a_slow_item_does_not_hold_up_the_others(self):
        gate = threading.Event()

        def work(item):
            if item == "slow":
                gate.wait(5)
            return item.upper()
        found = []
        for item, result in as_done(work, ["slow", "a", "b"], workers=2):
            found.append((item, result))
            if len(found) == 2:
                gate.set()
        self.assertEqual(found[-1], ("slow", "SLOW"))
        self.assertEqual(sorted(found[:2]), [("a", "A"), ("b", "B")])

    def test_stopping_early_drops_what_was_not_started(self):
        ran = []
        results = as_done(lambda item: ran.append(item), range(200), workers=1)
        next(results)
        results.close()
        self.assertLess(len(ran), 200)

    def test_an_error_reaches_whoever_asked(self):
        with self.assertRaises(ZeroDivisionError):
            list(as_done(lambda n: 1 // n, [0], workers=1))


class Directory(unittest.TestCase):
    def test_threads_that_ask_at_once_read_the_directory_once(self):
        reads, found = [], []

        def load():
            reads.append(1)
            time.sleep(0.05)
            return {"acme": {"name": "Acme"}}
        with mock.patch.object(company, "_yc_index", None), mock.patch.object(company, "_load_yc", load):
            askers = [threading.Thread(target=lambda: found.append(support.YC_LOOKUP("Acme, Inc."))) for _ in range(4)]
            for asker in askers:
                asker.start()
            for asker in askers:
                asker.join()
        self.assertEqual((len(reads), found), (1, [{"name": "Acme"}] * 4))


if __name__ == "__main__":
    unittest.main()
