"""Local synthetic-only benchmark harness for DuckDB + MLX.

Never benchmarks real operational traces by default.
Outputs timings and counts, not raw excerpts.
"""
from __future__ import annotations

import argparse
import filecmp
import json
import platform
import statistics
import tempfile
from pathlib import Path
from time import perf_counter

from analytics.native_analytics import MLXEvaluator, analyze
from analytics.quail_adapter import export_parquet


def benchmark(source: Path, tenant: str, model: str, repetitions: int) -> dict:
    if not 1 <= repetitions <= 20:
        raise ValueError("repetitions must be 1..20")
    with tempfile.TemporaryDirectory(prefix="loggify-synthetic-") as directory:
        root = Path(directory)
        parquet = root / "projection.parquet"
        count = export_parquet(source, parquet, tenant)
        start = perf_counter()
        evaluator = MLXEvaluator(model)
        load_seconds = perf_counter() - start
        durations = []
        summaries = []
        for iteration in range(repetitions):
            output = root / f"result-{iteration}.jsonl"
            result = analyze(parquet, output, tenant, evaluator)
            if iteration and not filecmp.cmp(root / "result-0.jsonl", output, shallow=False):
                raise RuntimeError("non-repeatable per-span findings")
            durations.append(result["elapsed_s"])
            summaries.append({key: result[key] for key in ("candidates", "flagged", "abstained")})
        if any(result != summaries[0] for result in summaries):
            raise RuntimeError("non-repeatable model triage counts; inspect before qualification")
        return {"platform": platform.platform(), "architecture": platform.machine(),
                "model_id": model, "source_rows": count, "runs": repetitions,
                "load_seconds": round(load_seconds, 3),
                "query_seconds_by_run": durations,
                "median_query_seconds": round(statistics.median(durations), 3),
                "max_query_seconds": round(max(durations), 3),
                "min_query_seconds": round(min(durations), 3),
                "results": summaries[0],
                "qualified": False,
                "note": "synthetic measurements only; no accuracy or privacy qualification"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic-jsonl", required=True, type=Path)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--acknowledge-synthetic", action="store_true")
    args = parser.parse_args()
    if not args.acknowledge_synthetic:
        parser.error("benchmark requires --acknowledge-synthetic")
    print(json.dumps(benchmark(args.synthetic_jsonl, args.tenant,
                               args.model, args.repetitions), indent=2))


if __name__ == "__main__":
    main()
