"""Loopback Arrow Flight check with Quail's released CPU oracle worker."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile

import pyarrow.parquet as pq

from analytics.quail_adapter import export_parquet, run_quail


def main():
    upstream = Path(os.environ["QUAIL_TEST_REPO"])
    tests = upstream / "tests"
    sys.path.insert(0, str(tests))
    spec = importlib.util.spec_from_file_location("flight_fixture", tests/"server/test_flight_server.py")
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        projection, out = root/"traces.parquet", root/"matches.parquet"
        export_parquet(Path("analytics/fixtures/synthetic_trace.jsonl"), projection, "synthetic")
        with fixture.serving(root/"server") as client:
            count = run_quail(projection, client.endpoint, "qwen3-4b-fp8", "h100-sxm",
                              out, tenant="synthetic")
        rows = pq.read_table(out)
        assert count == rows.num_rows == 2
        assert set(rows["span_id"].to_pylist()) == {"span-002", "span-004"}
        assert rows.column_names == ["tenant_id", "trace_id", "span_id", "agent_run_id"]
        print(rows.to_pylist())


if __name__ == "__main__":
    main()
