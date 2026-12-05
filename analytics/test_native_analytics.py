"""Dependency-free tests for native analytics control flow."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analytics.native_analytics import MLXEvaluator, analyze, parse_verdict


class Dummy:
    def evaluate(self, task, text):
        return "YES" if "contradiction" in text else "NO"


class NativeTests(unittest.TestCase):
    def test_strict_verdict(self):
        for value in ("yes indeed", "YES\nNO", "", "I think yes"):
            self.assertEqual(parse_verdict(value), "abstain")
        self.assertEqual(parse_verdict(" YES "), "yes")
        self.assertEqual(parse_verdict("no"), "no")

    def test_requires_macos_arm(self):
        with patch("analytics.native_analytics.platform.system", return_value="Linux"):
            with self.assertRaises(RuntimeError):
                MLXEvaluator("any-model")

    def test_invalid_task(self):
        with self.assertRaisesRegex(ValueError, "unknown task"):
            analyze(Path("/missing"), Path("/missing-out"), "tenant", Dummy(), task="other")

    def test_invalid_limit(self):
        with self.assertRaisesRegex(ValueError, "limit"):
            analyze(Path("/missing"), Path("/missing-out"), "tenant", Dummy(), limit=0)

    def test_invalid_tenant(self):
        with self.assertRaisesRegex(ValueError, "tenant"):
            analyze(Path("/missing"), Path("/missing-out"), "", Dummy())

    def test_no_result_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            result = Path(directory) / "existing.jsonl"
            result.write_text("unchanged", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                analyze(Path("/missing"), result, "tenant", Dummy())
            self.assertEqual(result.read_text(encoding="utf-8"), "unchanged")


if __name__ == "__main__":
    unittest.main()
