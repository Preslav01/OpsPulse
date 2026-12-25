import http.server
import json
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

from opspulse.__main__ import Snapshot, create_server, main
from opspulse.core import Check, Config, load_config, probe, run_checks, json_report, prometheus_report


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        code = {"/": 200, "/redirect": 302, "/missing": 404}.get(self.path, 500)
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "/")
        self.end_headers()

    def log_message(self, *args):
        pass


class ConfigTest(unittest.TestCase):
    def load(self, content):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checks.toml"
            path.write_text(content)
            return load_config(path)

    def test_valid(self):
        cfg = self.load('interval=5\n[[checks]]\nname="web"\nkind="http"\ntarget="https://example.org/"')
        self.assertEqual(cfg.interval, 5)
        self.assertEqual(cfg.checks[0].expected_status, 200)

    def test_invalid(self):
        for content in (
            "",
            'interval=0\n[[checks]]\nname="x"\nkind="tcp"\ntarget="localhost:10"',
            '[[checks]]\nname="x"\nkind="tcp"\ntarget="localhost:99999"',
            '[[checks]]\nname="x"\nkind="http"\ntarget="file:///tmp/test"',
            '[[checks]]\nname="x"\nkind="http"\ntarget="http://user:pass@localhost"',
            '[[checks]]\nname="x"\nkind="tcp"\ntarget="localhost:10"\ntimeout=0',
            '[[checks]]\nname="x"\nkind="tcp"\ntarget="localhost:10"\n[[checks]]\nname="x"\nkind="tcp"\ntarget="localhost:11"',
        ):
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.load(content)


class UnitProbeTest(unittest.TestCase):
    def test_http_success(self):
        with patch("opspulse.core.urllib.request.build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value.status = 200
            self.assertTrue(probe(Check("web", "http", "http://localhost/")).ok)

    def test_http_wrong_status(self):
        with patch("opspulse.core.urllib.request.build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value.status = 201
            self.assertFalse(probe(Check("web", "http", "http://localhost/")).ok)

    def test_http_error_expected(self):
        with patch("opspulse.core.urllib.request.build_opener") as build:
            build.return_value.open.side_effect = urllib.error.HTTPError(
                "http://localhost/", 404, "Not Found", {}, None)
            self.assertTrue(probe(Check("web", "http", "http://localhost/", expected_status=404)).ok)

    def test_tcp_success(self):
        with patch("opspulse.core.socket.create_connection") as connect:
            self.assertTrue(probe(Check("port", "tcp", "localhost:1234")).ok)
            connect.assert_called_once_with(("localhost", 1234), timeout=3.0)

    def test_tcp_failure(self):
        with patch("opspulse.core.socket.create_connection", side_effect=ConnectionRefusedError("refused")):
            self.assertFalse(probe(Check("port", "tcp", "localhost:1234")).ok)

    def test_reporting(self):
        config = Config((Check("a", "tcp", "localhost:10"), Check("b", "tcp", "localhost:11")))
        with patch("opspulse.core.socket.create_connection") as connect:
            connect.side_effect = lambda addr, **kwargs: MagicMock() if addr[1] == 10 else (_ for _ in ()).throw(ConnectionRefusedError())
            results = run_checks(config)
        self.assertFalse(json.loads(json_report(results))["ok"])
        self.assertIn('opspulse_check_up{check="a",kind="tcp"} 1', prometheus_report(results))
        self.assertIn('opspulse_check_up{check="b",kind="tcp"} 0', prometheus_report(results))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "checks.toml"
            file.write_text('[[checks]]\nname="port"\nkind="tcp"\ntarget="localhost:10"')
            with patch("opspulse.core.socket.create_connection"):
                self.assertEqual(main(["check", str(file)]), 0)
            with patch("opspulse.core.socket.create_connection", side_effect=ConnectionRefusedError()):
                self.assertEqual(main(["check", str(file)]), 1)
            self.assertEqual(main(["check", str(file) + "missing"]), 2)


class ProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError as error:
            raise unittest.SkipTest(f"Loopback bind forbidden: {error}") from error
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port
        cls.url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_http_success(self):
        self.assertTrue(probe(Check("web", "http", self.url)).ok)

    def test_wrong_status(self):
        self.assertFalse(probe(Check("web", "http", self.url + "/missing")).ok)

    def test_expected_error(self):
        self.assertTrue(probe(Check("web", "http", self.url + "/missing", expected_status=404)).ok)

    def test_no_redirect_follow(self):
        self.assertTrue(probe(Check("web", "http", self.url + "/redirect", expected_status=302)).ok)
        self.assertFalse(probe(Check("web", "http", self.url + "/redirect")).ok)

    def test_tcp_success(self):
        self.assertTrue(probe(Check("port", "tcp", f"127.0.0.1:{self.port}")).ok)

    def test_tcp_failure(self):
        with patch("opspulse.core.socket.create_connection", side_effect=ConnectionRefusedError("refused")):
            self.assertFalse(probe(Check("port", "tcp", "127.0.0.1:1")).ok)

    def test_output(self):
        cfg = Config((Check("a", "http", self.url), Check("b", "http", self.url + "/missing")))
        results = run_checks(cfg)
        self.assertFalse(json.loads(json_report(results))["ok"])
        self.assertIn('opspulse_check_up{check="a",kind="http"} 1', prometheus_report(results))
        self.assertIn('opspulse_check_up{check="b",kind="http"} 0', prometheus_report(results))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "checks.toml"
            for suffix, expected in (("/", 0), ("/missing", 1)):
                file.write_text(f'[[checks]]\nname="web"\nkind="http"\ntarget="{self.url}{suffix}"')
                self.assertEqual(main(["check", str(file), "--format", "json"]), expected)
            self.assertEqual(main(["check", str(file) + "missing"]), 2)

    def test_exporter(self):
        snapshot = Snapshot()
        server = create_server("127.0.0.1", 0, snapshot)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            with urllib.request.urlopen(url + "/healthz") as r:
                self.assertEqual(r.status, 200)
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url + "/readyz")
            self.assertEqual(error.exception.code, 503)
            snapshot.update([probe(Check("web", "http", self.url))])
            with urllib.request.urlopen(url + "/metrics") as r:
                self.assertIn(b"opspulse_check_up", r.read())
            with urllib.request.urlopen(url + "/readyz") as r:
                self.assertEqual(r.status, 200)
            snapshot.stale_after = -1
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url + "/readyz")
            self.assertEqual(error.exception.code, 503)
            with urllib.request.urlopen(url + "/status") as r:
                self.assertFalse(json.load(r)["fresh"])
            snapshot.stale_after = 120
            snapshot.update([probe(Check("web", "http", self.url + "/missing"))])
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url + "/readyz")
            self.assertEqual(error.exception.code, 503)
            with urllib.request.urlopen(url + "/status") as r:
                self.assertFalse(json.load(r)["ok"])
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == "__main__":
    unittest.main()
