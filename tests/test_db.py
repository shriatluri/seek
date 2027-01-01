"""Opening the database."""
import tempfile
import threading
import unittest

from tests import support  # noqa: F401
from seek import db


class NewDatabase(unittest.TestCase):
    def test_several_may_open_it_first(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        failed = []

        def go():
            try:
                db.connect(folder.name + "/seek.db").close()
            except Exception as err:  # noqa: BLE001 - whatever it is, the test reports it
                failed.append(err)
        threads = [threading.Thread(target=go) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(failed, [])


if __name__ == "__main__":
    unittest.main()
