"""Mocked DuckDB/Arrow contract tests (NOT real DuckDB execution)."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from analytics.native_analytics import analyze


class FakeDB:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.closed = False

    def execute(self, query, parameters):
        self.calls.append((query, parameters))
        return self

    def register(self, name, table):
        self.table_name = name

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


class FakeEvaluator:
    def __init__(self):
        self.seen = []

    def evaluate(self, task, text):
        self.seen.append(text)
        return "YES" if "contradiction" in text else "UNCLEAR"


class ContractTests(unittest.TestCase):
    def invoke(self, rows, foreign=False, limit=10):
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory) / "in.parquet"
            src.write_bytes(b"synthetic fake Parquet marker")
            dest = Path(directory) / "out.jsonl"
            fake = FakeDB(rows)
            evaluator = FakeEvaluator()
            duckdb = types.SimpleNamespace(connect=lambda **_: fake)
            with patch.dict(sys.modules, {"duckdb": duckdb}), patch(
                "analytics.native_analytics.read_reviewed_parquet",
                side_effect=ValueError("mixed tenant") if foreign else None,
            ):
                if foreign:
                    with self.assertRaisesRegex(ValueError, "mixed"):
                        analyze(src, dest, "tenant-a", evaluator, limit=limit)
                    self.assertFalse(dest.exists())
                    return fake, evaluator, None
                summary = analyze(src, dest, "tenant-a", evaluator, limit=limit)
                results = [json.loads(line) for line in dest.read_text().splitlines()]
                self.assertEqual(len(results), summary["candidates"])
                return fake, evaluator, results

    def test_synthetic_results_only_include_identifiers(self):
        rows = [("tenant-a", "trace-1", "span-1", "run-1", "explicit contradiction"),
                ("tenant-a", "trace-2", "span-2", "run-2", "unknown claim")]
        fake, evaluator, results = self.invoke(rows)
        self.assertTrue(fake.closed)
        self.assertEqual(evaluator.seen, ["explicit contradiction", "unknown claim"])
        self.assertEqual([x["verdict"] for x in results], ["yes", "abstain"])
        self.assertNotIn("analysis_text", results[0])
        self.assertNotIn("contradiction", json.dumps(results))
        self.assertIn("FROM projection", fake.calls[0][0])
        self.assertEqual(fake.calls[0][1], ["tenant-a", 11])

    def test_cross_tenant_rejected_before_inference(self):
        fake, evaluator, _ = self.invoke([], foreign=True)
        self.assertEqual(evaluator.seen, [])
        self.assertEqual(fake.calls, [])

    def test_more_rows_than_cap_rejected(self):
        with self.assertRaisesRegex(ValueError, "candidate limit"):
            self.invoke([("tenant-a", "t", "s", "r", "text")] * 2, limit=1)


if __name__ == "__main__":
    unittest.main()
