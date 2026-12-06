"""Opt-in Loggify -> Quail analytics adapter.

No imports or network effects on ordinary Loggify runtime paths.
Input is an independently reviewed, deliberately minimal NDJSON projection,
NOT raw OTLP payloads. This module cannot establish that text is deidentified.
"""
from __future__ import annotations

import argparse
import json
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


def load_projection(path: Path, tenant: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with path.open(encoding="utf-8") as stream:
        for index, line in enumerate(stream, 1):
            if not line.strip():
                continue
            if len(rows) >= MAX_ROWS:
                raise ValueError("row cap exceeded")
            try:
                rows.append(validate_record(json.loads(line), tenant))
            except (ValueError, json.JSONDecodeError) as error:
                raise ValueError(f"line {index}: {error}") from error
    if not rows:
        raise ValueError("empty projection")
    return rows


def export_parquet(source: Path, target: Path, tenant: str) -> int:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = load_projection(source, tenant)
    if target.exists():
        raise FileExistsError("refusing to overwrite an existing export")
    if target.parent.exists() and target.parent.is_symlink():
        raise ValueError("refusing symlink output directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(rows, schema=pa.schema([
        pa.field(field, pa.string(), nullable=False) for field in FIELDS
    ]))
    pq.write_table(table, target, compression="zstd")
    return len(rows)


def run_quail(parquet_file: Path, endpoint: str, model: str, device: str,
              output: Path) -> int:
    """Only sends approved analysis_text. Output contains trace identifiers."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    import quail

    parsed = urlsplit(endpoint)
    # Quail currently speaks unencrypted gRPC/Arrow Flight: never send
    # approved traces directly to a network host. Use an SSH tunnel to loopback.
    if parsed.scheme != "grpc" or parsed.hostname not in ("127.0.0.1", "localhost") or not parsed.port or parsed.username or parsed.password:
        raise ValueError("Quail requires grpc://127.0.0.1:PORT (local or tunneled)")
    if output.exists():
        raise FileExistsError("refusing to overwrite query output")
    table = pq.read_table(parquet_file)
    if set(table.column_names) != set(FIELDS):
        raise ValueError("unexpected Parquet fields")
    tenants = set(table.column("tenant_id").to_pylist())
    if len(tenants) != 1 or None in tenants:
        raise ValueError("Quail projection must contain exactly one tenant")
    # OpenTelemetry span IDs are not necessarily unique across all traces.
    table = table.append_column("document_id",
                                pa.array([str(i) for i in range(table.num_rows)]))
    query = """
    SELECT r.tenant_id, r.trace_id, r.span_id, r.agent_run_id
    FROM traces r
    WHERE r.event_type = 'agent_response'
      AND AI.IF(PROMPT(
        'Does this text clearly assert a tool result that is unsupported by the text itself? Answer yes only when explicit. {0}',
        r.analysis_text
      ))
    """
    with quail.Session(
        config=quail.EngineConfig(model=model, device=device),
        endpoint=endpoint,
    ) as session:
        session.register("traces", quail.DocumentProvider.from_table(
            table, id_col="document_id"))
        result = session.sql(query, dialect="bq").submit()
        for _ in result.watch():
            pass
        matches = result.result().collect()
    output.parent.mkdir(parents=True, exist_ok=True)
    import pyarrow.parquet as pq2
    pq2.write_table(matches, output, compression="zstd")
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
    evaluate.add_argument("--model", default="qwen3-4b-fp8")
    evaluate.add_argument("--device", default="h100-sxm")
    evaluate.add_argument("--approved-sanitized", action="store_true")
    args = parser.parse_args()
    if not args.approved_sanitized:
        parser.error("--approved-sanitized required (no raw prompts or clinical data)")
    if args.action == "export":
        print(f"exported {export_parquet(args.input, args.out, args.tenant)} rows")
    else:
        print(f"flagged {run_quail(args.input, args.endpoint, args.model, args.device, args.out)} spans")


if __name__ == "__main__":
    main()
