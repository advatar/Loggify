"""CPU-only tests for the fail-closed Quail projection boundary."""
import json
import tempfile
import unittest
from pathlib import Path

from analytics.quail_adapter import load_projection, validate_record, FIELDS


def sample(**changes):
    row = dict(tenant_id="tenant-a", trace_id="tr-1", span_id="sp-1",
               agent_run_id="run-1", event_type="agent_response",
               tool_status="ok", analysis_text="Synthetic tool result lacks evidence.")
    row.update(changes)
    return row


class ProjectionTests(unittest.TestCase):
    def test_allowed_row(self):
        self.assertEqual(validate_record(sample(), "tenant-a")["trace_id"], "tr-1")

    def test_tenant_mismatch_rejected(self):
        with self.assertRaisesRegex(ValueError, "tenant mismatch"):
            validate_record(sample(tenant_id="tenant-b"), "tenant-a")

    def test_extra_raw_prompt_rejected(self):
        with self.assertRaisesRegex(ValueError, "allowlisted"):
            validate_record(sample(prompt="private data"), "tenant-a")

    def test_missing_field_rejected(self):
        row = sample()
        del row["analysis_text"]
        with self.assertRaises(ValueError):
            validate_record(row, "tenant-a")

    def test_nonstring_rejected(self):
        with self.assertRaises(ValueError):
            validate_record(sample(analysis_text={"phi": "secret"}), "tenant-a")

    def test_oversized_text_rejected(self):
        with self.assertRaises(ValueError):
            validate_record(sample(analysis_text="x" * 2049), "tenant-a")

    def test_invalid_type_and_status_rejected(self):
        for row in (sample(tool_status="ignored"), sample(event_type="raw_prompt")):
            with self.assertRaises(ValueError):
                validate_record(row, "tenant-a")

    def test_line_number_on_invalid_row(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "rows.jsonl"
            path.write_text(json.dumps(sample()) + "\n" +
                            json.dumps(sample(tenant_id="other")) + "\n",
                            encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "line 2"):
                load_projection(path, "tenant-a")

    def test_empty_projection_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "empty.jsonl"
            path.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "empty projection"):
                load_projection(path, "tenant-a")

    def test_schema_is_intentionally_minimal(self):
        self.assertNotIn("prompt", FIELDS)
        self.assertNotIn("patient_id", FIELDS)
        self.assertNotIn("user_id", FIELDS)


if __name__ == "__main__":
    unittest.main()
