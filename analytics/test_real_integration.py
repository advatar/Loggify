"""Real DuckDB + PyArrow integration test; skipped when dependencies unavailable."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from analytics.quail_adapter import export_parquet
from analytics.native_analytics import analyze


class DeterministicEvaluator:
    def evaluate(self, task: str, text: str) -> str:
        if "contradicts" in text:
            return "YES"
        return "NO"


@unittest.skipUnless(
    importlib.util.find_spec("duckdb") and importlib.util.find_spec("pyarrow"),
    "requires duckdb and pyarrow (run locally to qualify actual SQL path)",
)
class RealDuckDBTests(unittest.TestCase):
    def make_rows(self, folder: Path, tenants=("tenant-a", "tenant-a", "tenant-a")):
        records = [
            {"tenant_id": tenants[0], "trace_id": "t-01", "span_id": "s-01",
             "agent_run_id": "r-01", "event_type": "tool_result",
             "tool_status": "ok", "analysis_text": "The tool returned 17."},
            {"tenant_id": tenants[1], "trace_id": "t-01", "span_id": "s-02",
             "agent_run_id": "r-01", "event_type": "agent_response",
             "tool_status": "ok",
             "analysis_text": "The response says 21 but the tool returned 17; contradicts evidence."},
            {"tenant_id": tenants[2], "trace_id": "t-02", "span_id": "s-03",
             "agent_run_id": "r-02", "event_type": "agent_response",
             "tool_status": "ok", "analysis_text": "Tool output was 5 and reply was 5."},
        ]
        source = folder / "projection.jsonl"
        source.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        return source

    def test_end_to_end_and_no_content_in_findings(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            source = self.make_rows(folder)
            parquet = folder / "projection.parquet"
            self.assertEqual(export_parquet(source, parquet, "tenant-a"), 3)
            output = folder / "findings.jsonl"
            result = analyze(parquet, output, "tenant-a", DeterministicEvaluator())
            self.assertEqual(result["candidates"], 2)
            self.assertEqual(result["flagged"], 1)
            findings = [json.loads(x) for x in output.read_text().splitlines()]
            self.assertEqual([x["span_id"] for x in findings], ["s-02", "s-03"])
            self.assertNotIn("returned 17", output.read_text())

    def test_cross_tenant_rejected_at_export(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            source = self.make_rows(folder, tenants=("tenant-a", "tenant-b", "tenant-a"))
            with self.assertRaisesRegex(ValueError, "tenant mismatch"):
                export_parquet(source, folder / "blocked.parquet", "tenant-a")


if __name__ == "__main__":
    unittest.main()
