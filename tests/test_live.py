"""No DNS or network access. Exercise the real HTTP parser with a mock TLS stream."""
import io
import socket
import sys
import unittest
from unittest.mock import patch, MagicMock

from assurance import live


class Live(unittest.TestCase):
    def setUp(self):
        self.lookup = self.enterContext(patch.object(socket, "getaddrinfo"))
        self.sock = self.enterContext(patch.object(socket, "socket"))
        self.tls = self.enterContext(patch.object(live.ssl, "SSLContext"))
        self.connection = self.tls.return_value.wrap_socket.return_value.__enter__.return_value
        self.lookup.return_value = [self.record("8.8.8.8")]

    @staticmethod
    def record(ip):
        return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))

    def reply(self, body, status=b"200 OK", headers=b""):
        message = b"HTTP/1.1 " + status + b"\r\nContent-Type: application/json\r\n" + headers + b"\r\n" + body
        self.connection.makefile.return_value = io.BytesIO(message)

    def test_pinned_public_get(self):
        self.reply(b'{"build": {"count": 12}}')
        body = live._get("demo.example.org", "/status")
        self.assertEqual(live._scalar(body, "build.count"), "12")
        self.lookup.assert_called_once_with("demo.example.org.", 443, socket.AF_INET, socket.SOCK_STREAM)
        raw = self.sock.return_value.__enter__.return_value
        raw.connect.assert_called_once_with(("8.8.8.8", 443))
        self.tls.assert_called_once_with(live.ssl.PROTOCOL_TLS_CLIENT)
        self.tls.return_value.wrap_socket.assert_called_once_with(raw, server_hostname="demo.example.org")
        self.connection.sendall.assert_called_once_with(
            b"GET /status HTTP/1.1\r\nHost: demo.example.org\r\nAccept: application/json\r\n"
            b"Accept-Encoding: identity\r\nConnection: close\r\n\r\n")

    def test_private_and_mixed_records_never_connected(self):
        for ip in ("127.0.0.1", "192.168.10.11", "169.254.169.254", "0.0.0.0", "224.1.1.1",
                   "100.64.10.1", "192.0.2.10", "192.88.99.2", "::1", "10.0.0.1"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                self.lookup.return_value = [self.record("8.8.8.8"), self.record(ip)]
                live._get("demo.example.org", "/")
        self.sock.assert_not_called()

    def test_target(self):
        self.assertEqual(live._target("https://demo.example.org"), ("demo.example.org", "/"))
        for url in ("http://demo.example.org", "https://127.0.0.1/", "https://host.local/",
                    "https://a.example.org?x=1", "https://user@a.example.org",
                    "https://a.example.org:443", "https://a.example.org/../a",
                    "https://a.example.org/%23", "https://a.example.org#frag",
                    "https://a.example.org\r\nHeader: value", "https://a.example.org//other"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                live._target(url)

    def test_no_redirects_no_unbounded_body(self):
        for body, status, headers in ((b'{}', b"302 Found", b"Location: https://b.example.org/\r\n"),
                                     (b'{}', b"200 OK", b"Content-Encoding: gzip\r\n"),
                                     (b'{}', b"200 OK", b"Content-Length: 3\r\n"),
                                     (b'a' * 65537, b"200 OK", b"")):
            self.reply(body, status, headers)
            with self.assertRaises(ValueError):
                live._get("demo.example.org", "/")
        self.assertEqual(self.lookup.call_count, 4)
        self.assertEqual(self.connection.sendall.call_count, 4)

    def test_only_bounded_scalar(self):
        for body in (b'{"x":true,"x":false}', b'{"x":[]}', b'{"y":0}', b'{"x":null}',
                     b'{"x":NaN}', b'{"x":1e9999}', b'{"x":"' + b'a'*161 + b'"}'):
            with self.assertRaises(ValueError):
                live._scalar(body, "x")
        self.assertEqual(live._scalar(b'{"x":"\\u001b[0m","other":"private"}', "x"), '"\\u001b[0m"')

    def test_no_authority_from_stdin(self):
        with patch.object(sys, "stdin", io.StringIO("GET demo.example.org\n")), self.assertRaises(ValueError):
            live.run()
        self.lookup.assert_not_called()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux terminal required")
    def test_confirmation_first(self):
        tty = MagicMock()
        tty.readline.side_effect = [b"https://demo.example.org/v1\n", b"build.count\n", b"yes\n"]
        with patch("termios.tcflush"), self.assertRaisesRegex(ValueError, "declined"):
            live._session(tty)
        self.assertIn(b"GET https://demo.example.org/v1 for build.count", tty.write.call_args.args[0])
        self.lookup.assert_not_called()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux terminal required")
    def test_terminal_success_and_deadline_cleanup(self):
        self.reply(b'{"build":{"count":0},"other":"private"}')
        tty = MagicMock()
        tty.readline.side_effect = [b"https://demo.example.org/v1\n", b"build.count\n", b"GET demo.example.org\n"]
        with patch("termios.tcflush"), patch.object(live.signal, "getitimer", return_value=(0, 0)), \
                patch.object(live.signal, "setitimer") as timer:
            live._session(tty)
        self.assertEqual([call.args[1] for call in timer.call_args_list], [15, 0])
        tty.write.assert_called_with(b"0\n")
        self.assertNotIn("private", str(tty.write.call_args_list))
