"""Instrument the unmodified serial pipeline with host wall clocks (macOS)."""
import argparse
import hashlib
import json
import math
import os
import re
import resource
import statistics
import subprocess
import tempfile
import threading
from pathlib import Path
from time import perf_counter, process_time
from unittest.mock import patch

import duckdb
import mlx.core as mx
from analytics.native_analytics import MLXEvaluator, analyze
from analytics.quail_adapter import export_parquet


def projection(i):
    value = 10 + i % 127
    claims = [f"Scale reads {value} g. Report: {value + 1} g.",
              f"Scale reads {value} g. Report: {value} g.",
              f"Scale unavailable. Report: {value} g."]
    return dict(tenant_id="synthetic", trace_id=f"t{i:05}", span_id="a",
                agent_run_id=f"r{i}", event_type="agent_response",
                tool_status="unknown", analysis_text=claims[i % 3])


def summarize(samples):
    ordered = sorted(samples)
    return {f"p{p}": ordered[math.ceil(p * len(ordered) / 100) - 1]
            for p in (50, 95, 99)}


def sample_gpu(stop, samples):
    while not stop.is_set():
        data = subprocess.check_output(["ioreg", "-r", "-c", "IOAccelerator", "-d", "1"])
        values = re.findall(rb'"Device Utilization %"=(\d+)', data)
        if values:
            samples.append(int(values[0]))
        stop.wait(2)


def measure(size, dest):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        source, parquet, out = (root / n for n in ("source", "data.parquet", "findings"))
        source.write_text("".join(json.dumps(projection(i)) + "\n" for i in range(size)))
        start, cpu = perf_counter(), process_time()
        export_parquet(source, parquet, "synthetic")
        exported = perf_counter()
        evaluator = MLXEvaluator(os.environ["LOGGIFY_TEST_MLX_MODEL"])
        mx.synchronize()
        loaded = perf_counter()
        latency, sql, encode, generation, gpu = [], [], [], [], []
        stop = threading.Event()
        sampler = threading.Thread(target=sample_gpu, args=(stop, gpu), daemon=True)
        sampler.start()

        def timed(fn, samples):
            def call(*args, **kwargs):
                t = perf_counter()
                result = fn(*args, **kwargs)
                samples.append(perf_counter() - t)
                return result
            return call

        connect = duckdb.connect

        class Connection:
            def __init__(self, **kwargs):
                self.connection = connect(**kwargs)
                self.execute_query = timed(self.connection.execute, sql)
                self.fetchone = timed(self.connection.fetchone, sql)
                self.fetchall = timed(self.connection.fetchall, sql)
                self.register = self.connection.register
                self.close = self.connection.close

            def execute(self, *args):
                self.execute_query(*args)
                return self

        evaluator.evaluate = timed(evaluator.evaluate, latency)
        evaluator.generate = timed(evaluator.generate, generation)
        tokenizer_type = type(evaluator.tokenizer)
        original_encode = evaluator.tokenizer.encode
        try:
            with patch.object(duckdb, "connect", Connection), patch.object(
                    tokenizer_type, "encode", lambda self, *a, **k: timed(original_encode, encode)(*a, **k),
                    create=True):
                counts = analyze(parquet, out, "synthetic", evaluator)
                mx.synchronize()
            finished = perf_counter()
            cpu_seconds = process_time() - cpu
        finally:
            stop.set()
            sampler.join()
        assert len(latency) == len(encode) == size == counts["candidates"]
        result = dict(size=size, wall_s=finished-start, export_s=exported-start,
                      init_s=loaded-exported, analyze_s=finished-loaded,
                      candidates_per_wall_s=size/(finished-start),
                      sql_s=sum(sql), encode_s=sum(encode),
                      generate_excluding_encode_s=sum(generation)-sum(encode),
                      candidate_ms=summarize([1000*x for x in latency]),
                      mlx_peak_bytes=mx.get_peak_memory(),
                      process_peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                      process_cpu_pct_one_core=100*cpu_seconds/(finished-start),
                      system_gpu_pct_mean=statistics.mean(gpu) if gpu else None,
                      gpu_samples=len(gpu), output_bytes=out.stat().st_size,
                      findings_sha256=hashlib.sha256(out.read_bytes()).hexdigest(),
                      counts=counts)
        dest.write_text(json.dumps(result, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("size", type=int, choices=[100, 1000, 10000])
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    measure(args.size, args.dest)
