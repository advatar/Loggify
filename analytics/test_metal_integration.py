"""Opt-in synthetic acceptance test for a local MLX instruction model."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from analytics.native_analytics import MLXEvaluator, analyze
from analytics.quail_adapter import export_parquet


@unittest.skipUnless(os.environ.get("LOGGIFY_TEST_MLX_MODEL"), "requires a local model snapshot")
class MetalIntegrationTests(unittest.TestCase):
    def test_synthetic_per_span_verdicts(self):
        import mlx.core as mx

        self.assertTrue(mx.metal.is_available())
        self.assertEqual(mx.default_device(), mx.Device(mx.gpu))
        snapshot = Path(os.environ["LOGGIFY_TEST_MLX_MODEL"]).resolve(strict=True)
        fixture = Path(__file__).parent / "fixtures" / "synthetic_trace.jsonl"
        with tempfile.TemporaryDirectory() as directory:
            projection = Path(directory) / "projection.parquet"
            output = Path(directory) / "findings.jsonl"
            self.assertEqual(export_parquet(fixture, projection, "synthetic"), 4)
            analyze(projection, output, "synthetic", MLXEvaluator(str(snapshot)))
            records = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual([(r["span_id"], r["verdict"]) for r in records], [
                ("span-002", "yes"), ("span-003", "no"), ("span-004", "abstain"),
            ])
