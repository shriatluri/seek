"""Connecting around a broken address family, and the order company boards are read in."""
import os
import socket
import time
import unittest
from unittest import mock

from tests import support
from seek import db, http, scan

V6, V4 = socket.AF_INET6, socket.AF_INET


def info(family, host):
    return (family, socket.SOCK_STREAM, 6, "", (host, 443))



class Cache(unittest.TestCase):
    def setUp(self):
        for path in http.config.cache_dir().glob("*.json"):
            path.unlink()

    def test_old_pages_go_and_paid_answers_stay_their_thirty_days(self):
        page = http.Response(200, "{}", "https://a.example")
        for key, ttl, age in (("new page", 3600, 0.5), ("old page", 3600, 2), ("paid", 30 * http.DAY, 20), ("old paid", 30 * http.DAY, 31)):
            http._cache_put(key, page, ttl)
            then = time.time() - age * http.DAY
            os.utime(str(http._cache_file(key, ttl)), (then, then))
        self.assertEqual(http.tidy_cache(), 2)
        self.assertIsNotNone(http._cache_get("new page", http.DAY))
        self.assertIsNotNone(http._cache_get("paid", 30 * http.DAY))
        self.assertEqual(http.tidy_cache(), 0)


class FakeNetwork:
    """Stands in for the socket module's two entry points. `outcome` maps a host to None or an error."""

    def __init__(self, infos, outcome):
        self.infos, self.outcome, self.tries = infos, outcome, []

    def getaddrinfo(self, *args):
        return list(self.infos)

    def socket(self, family, kind, proto):
        sock = mock.Mock()
        limits = []
        sock.settimeout.side_effect = limits.append
        sock.limits = limits

        def connect(target):
            self.tries.append((target[0], limits[-1]))
            result = self.outcome[target[0]]
            error = result(limits[-1]) if callable(result) else result
            if error:
                raise error
        sock.connect.side_effect = connect
        return sock


class ConnectTests(unittest.TestCase):
    def setUp(self):
        saved = set(http._dead_families)
        http._dead_families.clear()
        self.addCleanup(lambda: (http._dead_families.clear(), http._dead_families.update(saved)))

    def connect(self, infos, outcome, timeout=40):
        net = FakeNetwork(infos, outcome)
        with mock.patch.object(http.socket, "getaddrinfo", net.getaddrinfo), \
                mock.patch.object(http.socket, "socket", net.socket):
            try:
                return net, http._connect(("api.example", 443), timeout)
            except OSError as err:
                return net, err

    def test_hanging_ipv6_costs_one_short_wait_then_none(self):
        infos = [info(V6, "six-a"), info(V6, "six-b"), info(V4, "four")]
        outcome = {"six-a": socket.timeout(), "six-b": socket.timeout(), "four": None}
        net, sock = self.connect(infos, outcome)
        self.assertEqual(net.tries, [("six-a", http.CONNECT_TIMEOUT), ("four", http.CONNECT_TIMEOUT)])
        self.assertEqual(sock.limits[-1], 40)  # reading still gets the caller's timeout
        net, _ = self.connect(infos, outcome)
        self.assertEqual([host for host, _ in net.tries], ["four"])

    def test_working_ipv6_stays_first(self):
        net, _ = self.connect([info(V6, "six"), info(V4, "four")], {"six": None, "four": None})
        self.assertEqual([host for host, _ in net.tries], ["six"])
        self.assertEqual(http._dead_families, set())

    def test_one_silent_address_does_not_condemn_its_family(self):
        net, _ = self.connect([info(V4, "a"), info(V4, "b")], {"a": socket.timeout(), "b": None})
        self.assertEqual([host for host, _ in net.tries], ["a", "b"])
        self.assertEqual(http._dead_families, set())

    def test_slow_network_still_gets_the_full_timeout(self):
        slow = lambda limit: socket.timeout() if limit < 10 else None
        net, sock = self.connect([info(V4, "a")], {"a": slow})
        self.assertEqual(net.tries, [("a", http.CONNECT_TIMEOUT), ("a", 40)])
        self.assertFalse(isinstance(sock, OSError))

    def test_refused_everywhere_raises_without_a_second_round(self):
        net, err = self.connect([info(V6, "six"), info(V4, "four")],
                                {"six": ConnectionRefusedError(), "four": ConnectionRefusedError()})
        self.assertIsInstance(err, ConnectionRefusedError)
        self.assertEqual(len(net.tries), 2)


class BoardOrderTests(unittest.TestCase):
    def test_boards_waiting_longest_are_read_first(self):
        conn = support.fresh_db()
        for name, stamp in (("Alpha", "2027-01-02T00:00:00Z"), ("Beta", None), ("Gamma", "2027-01-01T00:00:00Z")):
            conn.execute("INSERT INTO boards (ats, token, company_name, last_scan) VALUES ('ashby', ?, ?, ?)",
                         (name.lower(), name, stamp))
        seen = []
        with mock.patch.object(scan.ats, "list_jobs", lambda ats, token, name=None: seen.append(name) or []), \
                mock.patch.object(scan, "BOARD_WORKERS", 1):
            scan.scan(conn, support.PROFILE, ["boards"])
        self.assertEqual(seen, ["Beta", "Gamma", "Alpha"])
        self.assertTrue(all(row["last_scan"] > "2027" for row in db.rows(conn, "SELECT last_scan FROM boards")))


if __name__ == "__main__":
    unittest.main()
