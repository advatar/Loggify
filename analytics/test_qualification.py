"""Defensive acceptance checks for local synthetic projections and findings."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    pa = pq = None

from analytics.native_analytics import analyze
from analytics.quail_adapter import export_parquet, load_projection, run_quail
from test_quail_adapter import sample


@unittest.skipUnless(pa, "requires installed PyArrow")
class QualificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/"rows.jsonl"
        self.source.write_text(json.dumps(sample())+"\n")
        self.parquet = self.root/"data.parquet"
        self.out = self.root/"findings"

    def test_owner_private_export_and_findings(self):
        old = os.umask(0o022)
        try:
            export_parquet(self.source, self.parquet, "tenant-a")
            analyze(self.parquet, self.out, "tenant-a", Mock(evaluate=Mock(return_value="NO")))
        finally:
            os.umask(old)
        self.assertEqual(self.parquet.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)

    def test_write_failure_does_not_publish_partial_export(self):
        def interrupted(table, stream, **kwargs):
            if isinstance(stream, Path):
                stream.write_bytes(b"incomplete")
            else:
                stream.write(b"incomplete")
            raise OSError("interrupted")
        with patch.object(pq, "write_table", interrupted), self.assertRaises(OSError):
            export_parquet(self.source, self.parquet, "tenant-a")
        self.assertFalse(self.parquet.exists())

    def test_duplicate_json_keys(self):
        self.source.write_text('{"tool_status":"unknown",'+json.dumps(sample())[1:])
        with self.assertRaises(ValueError):
            load_projection(self.source, "tenant-a")

    def test_json_record_size_includes_whitespace(self):
        self.source.write_text(" " * 65536 + json.dumps(sample()))
        with self.assertRaises(ValueError):
            load_projection(self.source, "tenant-a")

    def test_duplicate_correlation_rejected(self):
        self.source.write_text(self.source.read_text()*2)
        with self.assertRaises(ValueError):
            export_parquet(self.source, self.parquet, "tenant-a")

    def test_filtered_row_must_be_valid_before_inference(self):
        rows = [sample(), sample(span_id="tool", event_type="tool_result", analysis_text=None)]
        pq.write_table(pa.Table.from_pylist(rows), self.parquet)
        model = Mock(evaluate=Mock(return_value="NO"))
        with self.assertRaises(ValueError):
            analyze(self.parquet, self.out, "tenant-a", model)
        model.evaluate.assert_not_called()

    def test_mixed_tenant_in_excluded_row(self):
        rows = [sample(), sample(span_id="tool", tenant_id="other", event_type="tool_result")]
        pq.write_table(pa.Table.from_pylist(rows), self.parquet)
        model = Mock()
        with self.assertRaises(ValueError):
            analyze(self.parquet, self.out, "tenant-a", model)
        model.evaluate.assert_not_called()

    def test_corrupt_parquet_creates_no_findings(self):
        self.parquet.write_bytes(b"synthetic invalid file")
        with self.assertRaises(ValueError):
            analyze(self.parquet, self.out, "tenant-a", Mock())
        self.assertFalse(self.out.exists())

    def test_quail_rejects_unexpected_result_before_publishing(self):
        export_parquet(self.source, self.parquet, "tenant-a")
        from unittest.mock import MagicMock
        quail = MagicMock()
        session = quail.Session.return_value.__enter__.return_value
        run = session.sql.return_value.submit.return_value
        run.result.return_value.collect.return_value = pa.Table.from_pylist([sample(tenant_id="other")])
        with patch.dict("sys.modules", quail=quail), self.assertRaises(ValueError):
            run_quail(self.parquet, "grpc://127.0.0.1:50051", "example", "example",
                      self.out, tenant="tenant-a")
        self.assertFalse(self.out.exists())

    def test_quail_rejects_foreign_identity_with_valid_schema(self):
        from unittest.mock import MagicMock
        export_parquet(self.source, self.parquet, "tenant-a")
        quail = MagicMock()
        session = quail.Session.return_value.__enter__.return_value
        run = session.sql.return_value.submit.return_value
        run.result.return_value.collect.return_value = pa.table({"document_id": ["unknown-run"]})
        with patch.dict("sys.modules", quail=quail), self.assertRaisesRegex(ValueError, "uncorrelated"):
            run_quail(self.parquet, "grpc://127.0.0.1:50051", "example", "example",
                      self.out, tenant="tenant-a")
        self.assertFalse(self.out.exists())

    def test_input_must_be_regular_file_without_final_symlink(self):
        link = self.root/"reviewed"
        link.symlink_to(self.source)
        with self.assertRaises(OSError):
            load_projection(link, "tenant-a")

    def test_competing_publishers_preserve_one_complete_file(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from analytics.projection_io import publish

        ready = Barrier(2)
        def writer(value):
            try:
                with publish(self.out) as stream:
                    stream.write(value)
                    ready.wait(timeout=5)
                return value
            except FileExistsError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            successes = [r for r in pool.map(writer, [b"first", b"second"]) if r is not None]
        self.assertEqual(successes, [self.out.read_bytes()])

    def test_rejects_projection_metadata_over_row_budget(self):
        export_parquet(self.source, self.parquet, "tenant-a")
        with patch("analytics.quail_adapter.MAX_ROWS", 0), self.assertRaisesRegex(ValueError, "row count"):
            analyze(self.parquet, self.out, "tenant-a", Mock())

    def test_quail_registers_only_selected_excerpts_and_opaque_ids(self):
        from unittest.mock import MagicMock
        self.source.write_text(json.dumps(sample(event_type="tool_result"))+"\n"+
                               json.dumps(sample(span_id="sp-2", analysis_text="reviewed reply"))+"\n")
        export_parquet(self.source, self.parquet, "tenant-a")
        quail = MagicMock()
        def verify(table, *, id_col):
            self.assertEqual(id_col, "document_id")
            self.assertEqual(set(table.column_names), {"document_id", "analysis_text"})
            self.assertEqual(table["analysis_text"].to_pylist(), ["reviewed reply"])
            run = quail.Session.return_value.__enter__.return_value.sql.return_value.submit.return_value
            run.result.return_value.collect.return_value = table.select(["document_id"])
        quail.DocumentProvider.from_table.side_effect = verify
        with patch.dict("sys.modules", quail=quail):
            self.assertEqual(run_quail(self.parquet, "grpc://127.0.0.1:50051", "example", "example",
                                       self.out, tenant="tenant-a"), 1)
        self.assertEqual(pq.read_table(self.out)["span_id"].to_pylist(), ["sp-2"])
