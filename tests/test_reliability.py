import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from opspulse.__main__ import Snapshot, main, monitor_metrics
from opspulse.core import Check, Result, load_config, probe, json_report


class ReliabilityTest(unittest.TestCase):
    def config(self, settings="", check_settings=""):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "checks.toml"
            file.write_text(settings + '\n[[checks]]\nname="web"\nkind="http"\ntarget="http://localhost/"\n' + check_settings)
            return load_config(file)

    def test_config_settings(self):
        config = self.config("interval=5\nstale_after=30", "retries=2\nretry_delay=1")
        self.assertEqual(config.stale_after, 30)
        self.assertEqual(config.checks[0].retries, 2)
        self.assertEqual(config.checks[0].retry_delay, 1)

    def test_config_rejects_bad_values(self):
        for setting in ("retries=6", "retries=true", "retries=-1", "retry_delay=0", "retry_delay=31"):
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                self.config(check_settings=setting)
        with self.assertRaises(ValueError):
            self.config("interval=10\nstale_after=5")

    def test_retry_success(self):
        check = Check("web", "http", "http://localhost", retries=3)
        bad = Result("web", "http", check.target, False, 2, "failed")
        good = Result("web", "http", check.target, True, 2, "passed")
        with patch("opspulse.core._probe_once", side_effect=[bad, good]) as attempt, patch("opspulse.core.time.sleep") as sleep:
            result = probe(check)
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(attempt.call_count, 2)
        sleep.assert_called_once_with(0.5)

    def test_retry_exhausted(self):
        check = Check("web", "http", "http://localhost", retries=2)
        bad = Result("web", "http", check.target, False, 2, "failed")
        with patch("opspulse.core._probe_once", return_value=bad) as attempt, patch("opspulse.core.time.sleep") as sleep:
            result = probe(check)
        self.assertFalse(result.ok)
        self.assertEqual(result.attempts, 3)
        self.assertEqual(attempt.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_initial_metrics(self):
        snapshot = Snapshot()
        self.assertFalse(snapshot.fresh(snapshot.get()))
        metrics = monitor_metrics(None, False, None)
        self.assertIn("opspulse_snapshot_fresh 0", metrics)
        self.assertIn("opspulse_cycles_total 0", metrics)

    def test_snapshot_counters_and_staleness(self):
        snapshot = Snapshot(stale_after=30)
        good = Result("web", "http", "http://localhost", True, 2, "passed")
        bad = Result("web", "http", "http://localhost", False, 3, "failed", 2)
        snapshot.update([good], 0.1)
        old = snapshot.get()
        snapshot.update([bad], 0.2)
        cycle = snapshot.get()
        self.assertTrue(old.results[0].ok)
        self.assertEqual(cycle.cycles, 2)
        self.assertTrue(snapshot.fresh(cycle, 30))
        self.assertFalse(snapshot.fresh(cycle, 30.001))
        metrics = monitor_metrics(cycle, False, 31)
        self.assertIn('opspulse_check_results_total{check="web",kind="http",outcome="success"} 1', metrics)
        self.assertIn('opspulse_check_results_total{check="web",kind="http",outcome="failure"} 1', metrics)
        self.assertIn('opspulse_check_attempts{check="web",kind="http"} 2', metrics)
        self.assertIn("opspulse_snapshot_fresh 0", metrics)
        self.assertFalse(json.loads(json_report(cycle.results, fresh=False))["fresh"])

    def test_validate_does_not_probe(self):
        with patch("opspulse.__main__.load_config", return_value=self.config()), patch("opspulse.__main__.run_checks") as run:
            self.assertEqual(main(["validate", "unused"]), 0)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
