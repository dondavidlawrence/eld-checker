import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eld_checker.source import load_live, load_snapshot, SourceUnavailable
from scripts.weekly_check import collect, publish


class WeeklyCheckTests(unittest.TestCase):
    def test_success_uses_both_live_lists_and_lookup(self):
        pages = Path(__file__).parent / "fixtures"
        ds = load_live(fetch=lambda url, timeout: (
            pages / ("registered_sample.html" if "Registered" in url else "revoked_sample.html")
        ).read_text())
        with patch("eld_checker.source.load_live", return_value=ds):
            result = collect()
        self.assertEqual(result["status"], "Verified")
        self.assertEqual(result["counts"], {"registered": 3, "revoked": 3})
        self.assertEqual(result["example_lookup"]["status"], "Revoked")
        self.assertEqual(len(result["records"]), 6)
        self.assertEqual(set(result["records"][0]), {"id", "name", "model", "company", "status", "listed_status", "date"})

    def test_unavailable_and_snapshot_fail_closed(self):
        for kwargs in ({"side_effect": SourceUnavailable("test outage")},
                       {"return_value": load_snapshot()}):
            with patch("eld_checker.source.load_live", **kwargs):
                result = collect()
            self.assertEqual(result["status"], "Couldn't verify")
            self.assertIsNone(result["counts"])
            self.assertIsNone(result["data_checked_at"])
            self.assertIsNone(result["example_lookup"])
            self.assertEqual(result["records"], [])

    def test_preflight_failure_does_not_fetch(self):
        with patch("eld_checker.source.load_live") as fetch:
            result = collect(preflight_failed=True)
        fetch.assert_not_called()
        self.assertEqual(result["status"], "Couldn't verify")

    def test_failed_report_replaces_previous_success(self):
        from json import loads
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            readme = root / "README.md"
            readme.write_text("intro\n<!-- weekly-live-check -->\n**Last checked:** OLD SUCCESS\n<!-- /weekly-live-check -->\nend\n")
            report = root / "results/latest.json"
            report.parent.mkdir()
            report.write_text('{"status":"Verified","counts":{"registered":100,"revoked":10}}')
            dataset = root / "results/eld-list.json"
            dataset.write_text('{"status":"Verified","records":[{"id":"OLD"}]}')
            publish(collect(preflight_failed=True), readme, report, dataset)
            self.assertEqual(loads(dataset.read_text())["records"], [])
            self.assertEqual(loads(dataset.read_text())["status"], "Couldn't verify")
            self.assertIn("Couldn't verify", readme.read_text())
            self.assertNotIn("OLD SUCCESS", readme.read_text())
            self.assertIsNone(loads(report.read_text())["counts"])
