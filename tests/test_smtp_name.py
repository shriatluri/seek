"""What a company's mail server is told about the computer that asks."""
import unittest
from unittest import mock

from tests import support  # noqa: F401 - isolates the environment
from seek.emails import smtp


class Greeting(unittest.TestCase):
    def test_this_computers_name_is_neither_looked_up_nor_sent(self):
        with mock.patch.object(smtp.smtplib, "SMTP") as server, mock.patch("socket.getfqdn", side_effect=AssertionError):
            server.return_value.mail.return_value = (550, b"no")
            smtp.verify("acme.example", ["a@acme.example"], [(1, "mx.acme.example")])
        self.assertEqual(server.call_args[1]["local_hostname"], "[127.0.0.1]")
        server.return_value.ehlo.assert_called_with("[127.0.0.1]")


if __name__ == "__main__":
    unittest.main()
