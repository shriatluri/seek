"""Helpers shared across the package."""
import threading
import unittest

from tests import support  # noqa: F401 - isolates the environment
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


if __name__ == "__main__":
    unittest.main()
