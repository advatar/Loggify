"""Opt-in Loggify -> Quail analytics adapter.

No imports or network effects on ordinary Loggify runtime paths.
Input is an independently reviewed, deliberately minimal NDJSON projection,
NOT raw OTLP payloads. This module cannot establish that text is deidentified.
"""
from __future__ import annotations

import argparse
import json
from uuid import uuid4

from analytics.projection_io import input_file, publish
from urllib.parse import urlsplit
from pathlib import Path

FIELDS = ("tenant_id", "trace_id", "span_id", "agent_run_id", "event_type",
          "tool_status", "analysis_text")
MAX_TEXT = 2048
MAX_ROWS = 100_000
STATUS = frozenset({"ok", "error", "denied", "timeout", "unknown"})
EVENTS = frozenset({"tool_result", "agent_response", "policy_check"})


def validate_record(obj: object, tenant: str) -> dict[str, str]:
    if not isinstance(obj, dict) or set(obj) != set(FIELDS):
        raise ValueError("record must contain exactly the allowlisted fields")
    if any(not isinstance(obj[key], str) for key in FIELDS):
        raise ValueError("all projected fields must be strings")
    if obj["tenant_id"] != tenant:
        raise ValueError("tenant mismatch (cross-tenant exports forbidden)")
    if any(not obj[key] or len(obj[key]) > 128 for key in
           ("tenant_id", "trace_id", "span_id", "agent_run_id")):
        raise ValueError("missing or oversized identifiers")
    if obj["event_type"] not in EVENTS or obj["tool_status"] not in STATUS:
        raise ValueError("unknown event or tool status")
    if len(obj["analysis_text"]) > MAX_TEXT:
        raise ValueError("analysis_text exceeds limit")
    if "\x00" in obj["analysis_text"]:
        raise ValueError("NUL in analysis_text")
    return {key: obj[key] for key in FIELDS}


def unique_keys(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate JSON field")
    return record


def check_identity(row, seen):
    key = row["tenant_id"], row["trace_id"], row["span_id"]
    if key in seen:
        raise ValueError("duplicate trace/span identity")
    seen.add(key)


def load_projection(path: Path, tenant: str) -> list[dict[str, str]]:
    rows = []
    seen = set()
    with input_file(path) as stream:
        for index, line in enumerate(iter(lambda: stream.readline(32769), b""), 1):
            if len(line) > 32768:
                raise ValueError(f"line {index}: serialized record exceeds 32 KiB")
            if not line.strip():
                continue
            if len(rows) >= MAX_ROWS:
                raise ValueError("row cap exceeded")
            try:
                obj = json.loads(line.decode("utf-8"), object_pairs_hook=unique_keys)
                row = validate_record(obj, tenant)
                check_identity(row, seen)
                rows.append(row)
            except ValueError as error:
                raise ValueError(f"line {index}: {error}") from error
    if not rows:
        raise ValueError("empty projection")
    return rows


def read_reviewed_parquet(path: Path, tenant: str):
    """Read one bounded snapshot and validate every row before backend selection."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    with input_file(path) as stream:
        reader = pq.ParquetFile(stream, thrift_string_size_limit=2**20,
                                thrift_container_size_limit=2**20)
        schema = reader.schema_arrow
        if sorted(schema.names) != sorted(FIELDS) or any(t != pa.string() for t in schema.types):
            raise ValueError("invalid projection schema")
        meta = reader.metadata
        if not 0 < meta.num_rows <= MAX_ROWS:
            raise ValueError("invalid projection row count")
        if sum(meta.row_group(i).total_byte_size for i in range(meta.num_row_groups)) > 512 * 1024**2:
            raise ValueError("decoded projection exceeds byte limit")
        seen = set()
        batches = []
        for batch in reader.iter_batches(batch_size=1024):
            for row in batch.to_pylist():
                validate_record(row, tenant)
                check_identity(row, seen)
            batches.append(batch)
    return pa.Table.from_batches(batches, schema=schema)


def export_parquet(source: Path, target: Path, tenant: str) -> int:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = load_projection(source, tenant)
    if target.exists():
        raise FileExistsError("refusing to overwrite an existing export")
    if target.parent.exists() and target.parent.is_symlink():
        raise ValueError("refusing symlink output directory")
    table = pa.Table.from_pylist(rows, schema=pa.schema([
        pa.field(field, pa.string(), nullable=False) for field in FIELDS
    ]))
    with publish(target) as stream:
        pq.write_table(table, stream, compression="zstd")
    return len(rows)


def run_quail(parquet_file: Path, endpoint: str, model: str, device: str,
              output: Path, *, tenant: str) -> int:
    """Register the reviewed projection with a local or tunneled Quail server."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    import quail

    parsed = urlsplit(endpoint)
    # Quail currently speaks unencrypted gRPC/Arrow Flight: never send
    # approved traces directly to a network host. Use an SSH tunnel to loopback.
    if parsed.scheme != "grpc" or parsed.hostname not in ("127.0.0.1", "localhost") or not parsed.port or parsed.username or parsed.password:
        raise ValueError("Quail requires grpc://127.0.0.1:PORT (local or tunneled)")
    if output.exists():
        raise FileExistsError("refusing to overwrite query output")
    table = read_reviewed_parquet(parquet_file, tenant)
    candidates = table.filter(pc.equal(table["event_type"], "agent_response"))
    ids = ("tenant_id", "trace_id", "span_id", "agent_run_id")
    identities = candidates.select(ids)
    if candidates.num_rows == 0:
        with publish(output) as stream:
            pq.write_table(identities, stream, compression="zstd")
        return 0
    run_id = uuid4().hex
    keys = [f"{run_id}_{i}" for i in range(candidates.num_rows)]
    documents = pa.table({"document_id": keys, "analysis_text": candidates["analysis_text"]})
    table_name = "traces_" + run_id
    query = f"""
    SELECT r.document_id
    FROM {table_name} r
    WHERE AI_FILTER(PROMPT(
        'Does this text clearly assert a tool result that is unsupported by the text itself? Answer yes only when explicit. {{0}}',
        r.analysis_text
    ))
    """
    with quail.Session(
        config=quail.EngineConfig(model=model, device=device),
        endpoint=endpoint,
    ) as session:
        session.register(table_name, quail.DocumentProvider.from_table(
            documents, id_col="document_id"))
        result = session.sql(query).submit()
        for _ in result.watch():
            pass
        matches = result.result().collect()
    if matches.column_names not in (["document_id"], ["r.document_id"]) or matches.schema.types != [pa.string()]:
        raise ValueError("unexpected Quail result schema")
    positions = dict(zip(keys, range(len(keys))))
    selected = []
    for key in matches.column(0).to_pylist():
        position = positions.pop(key, None)
        if position is None:
            raise ValueError("uncorrelated or duplicate Quail finding")
        selected.append(position)
    matches = identities.take(pa.array(selected, type=pa.int64()))
    with publish(output) as stream:
        pq.write_table(matches, stream, compression="zstd")
    return matches.num_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    export = modes.add_parser("export", help="validated NDJSON -> Parquet")
    export.add_argument("--input", type=Path, required=True)
    export.add_argument("--out", type=Path, required=True)
    export.add_argument("--tenant", required=True)
    export.add_argument("--approved-sanitized", action="store_true",
                        help="operator attests projection was reviewed")
    evaluate = modes.add_parser("evaluate", help="run experimental Quail filter")
    evaluate.add_argument("--input", type=Path, required=True)
    evaluate.add_argument("--out", type=Path, required=True)
    evaluate.add_argument("--endpoint", required=True)
    evaluate.add_argument("--tenant", required=True)
    evaluate.add_argument("--model", default="qwen3-4b-fp8")
    evaluate.add_argument("--device", default="h100-sxm")
    evaluate.add_argument("--approved-sanitized", action="store_true")
    args = parser.parse_args()
    if not args.approved_sanitized:
        parser.error("--approved-sanitized required (no raw prompts or clinical data)")
    if args.action == "export":
        print(f"exported {export_parquet(args.input, args.out, args.tenant)} rows")
    else:
        print(f"flagged {run_quail(args.input, args.endpoint, args.model, args.device, args.out, tenant=args.tenant)} spans")


if __name__ == "__main__":
    main()
