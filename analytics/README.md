# Experimental Quail analytics adapter (issue #14)

This is **not part of gateway ingestion**. The production SDKs, gateway,
Collector, storage and ordinary operational logging do not import Quail.

Quail is an optional, GPU-backed **offline analysis** of pre-approved
trace projections. The adapter does not read arbitrary OTLP, prompts,
conversations, patient records, account identifiers or request bodies.
It only accepts exactly seven fields. Analysis text is provided by an
independent controlled projection step and **cannot be assumed safe**
merely because it passes this schema. Human review / an external
sanitization and authorization pipeline is required before export.

## Requirements

- Python 3.12, `pyarrow` for Arrow/Parquet export
- `quail-engine` and supported CUDA GPU for evaluation only
- A protected private Quail service on loopback or an authenticated tunnel
- Separate tenant-scoped reviewed JSONL files, and explicit operator approval

Install in an isolated virtual environment:

```sh
python3.12 -m venv .venv-quail
. .venv-quail/bin/activate
pip install pyarrow
# Only on an approved supported CUDA host:
pip install quail-engine
```

A projection input file has one object per line, containing **exactly**:
`tenant_id`, `trace_id`, `span_id`, `agent_run_id`, `event_type`,
`tool_status` and `analysis_text`. Restrict `analysis_text` to an
approved short analytical excerpt / synthetic material, not full prompts.
The operator flag is an attestation, **not an automatic deidentifier**.

```sh
python -m unittest discover -s analytics -p 'test_*.py'
python -m analytics.quail_adapter export \
  --input /secure/reviewed/tenant-a.jsonl \
  --out /secure/exports/tenant-a.parquet \
  --tenant tenant-a --approved-sanitized

python -m analytics.quail_adapter evaluate \
  --input /secure/exports/tenant-a.parquet \
  --out /secure/findings/tenant-a.parquet \
  --endpoint grpc://127.0.0.1:50051 --tenant tenant-a \
  --approved-sanitized
```

The example predicate searches for *potential* unsupported assertions
in agent responses. It is an exploratory evaluation, not a compliance
verdict. Only trace identifiers are selected as output. Independently
check model accuracy, false positives and negatives before any use.
No automatic updates to Align, Decide, agent policy or care plans.

## Operational restrictions

1. **Fail closed.** Export requires explicit acknowledgement, exact fields,
   matching tenant, bounded text and valid enumerations. Do not mix tenants.
   Store export files and results on encrypted restricted storage.
2. **No automatic content capture.** Keep prompts, credentials, PHI/PII,
   model raw outputs and conversations out of the projection. Attribute
   allowlisting alone does not detect sensitive words in `analysis_text`.
3. **Endpoint trust.** Current Quail Server uses unencrypted gRPC. The adapter permits only
   `grpc://127.0.0.1:PORT` (or `localhost`) for safety. For a remote
   CUDA host, use an authenticated SSH tunnel into loopback. Set
   `QUAIL_SERVER_TOKEN` on both server and client. A token alone is NOT
   transport encryption. Validate residency and model provenance separately.
4. **No capacity/security claim.** The Quail-GPU query has not been run
   on a supported GPU for this integration. Its API may change; pin a
   tested dependency revision before promotion.
5. **No continuous export by default.** Do not attach this path to public
   OTLP ingestion, mobile clients or automatic production forwarding.

## Follow-on acceptance gates

- Synthetic trace fixture, standalone export test with PyArrow, and
  GPU-backed Quail result verified against hand-labeled evidence.
- Enforced trusted export approval (not just CLI attestation), authenticated
  service-to-service identity and per-tenant data access controls.
- Model/configuration revision recorded with result metadata; document
  error rates and abstentions. Evaluate adversarial prompt injection.
- Benchmark Quail against conventional SQL + model inference on the same
  trace corpus and hardware; measure throughput, accuracy, p95, token use,
  VRAM and total cost. Report cold/warm runs separately.
- Retention, deletion, key rotation, residency and independent security
  review before using operational traces.

Quail upstream: https://github.com/fsdatalab/quail
Docs: https://fsdatalab.github.io/quail/docs

## Apple Silicon native path (experimental)

The `native_analytics.py` adapter uses **DuckDB** for strict SQL prefiltering
and **MLX LM** for model-based triage. It does not need NVIDIA CUDA. It is
opt-in; it does not change gateway ingestion. It accepts only the same
operator-reviewed Parquet projection exported above.

On an Apple Silicon Mac with a local Python 3.11+ environment:

```sh
python3 -m venv .venv-analytics
source .venv-analytics/bin/activate
pip install duckdb pyarrow mlx-lm
python -m unittest discover -s analytics -p 'test_*.py' -v
python -m analytics.native_analytics \
  --input /secure/exports/tenant-a.parquet \
  --out /secure/findings/tenant-a.jsonl \
  --tenant tenant-a \
  --model mlx-community/Llama-3.2-3B-Instruct-4bit \
  --approved-sanitized
```

The model above is an example compatible model, not an approved or validated
production model. Download only after verifying the model origin, license
and version, and operate completely offline for restricted data. MLX model
initialization may fetch weights if not cached.

The adapter validates every Parquet row against the requested tenant and
registers that Arrow snapshot with DuckDB. SQL filters for agent responses. The evaluator receives only approved
`analysis_text` excerpts. Outcomes are strictly `yes`, `no` or
`abstain`; no raw excerpt or completion is written to the result file.
A `yes` verdict is an **unqualified candidate for human review**, never
an authorization or a clinical safety determination.

### Validation distinction

Pure Python tests exercise guardrails and mocked DuckDB/Arrow contracts.
They are **not a substitute** for real DuckDB/PyArrow fixture tests, MLX
model execution, model-accuracy evaluation, Apple Metal profiling, or a
Quail CUDA end-to-end run. Capture the exact dependency versions, model
revision, hashes, host OS/hardware and commands for reproduction.

Do not turn this prototype into an automated pipeline until access approval,
tenant-enforced storage, data deletion, restricted output permissions, and
prompt-injection evaluation are independently qualified.

### Current Quail server transport (checked December 5, 2026)

Quail's current public server manual documents Arrow Flight over gRPC and
explicitly says it does **not** encrypt traffic. A compatible endpoint is
`grpc://127.0.0.1:50051`, including when reached through an authenticated
SSH forward to a supported CUDA host. Do not bind the server to a public
interface. See https://fsdatalab.github.io/quail/docs/user-guide/server .

### Reproducible synthetic benchmark on Apple Silicon

After installing the native dependencies, run:

```sh
python -m analytics.benchmark_native \
  --synthetic-jsonl analytics/fixtures/synthetic_trace.jsonl \
  --tenant synthetic \
  --model mlx-community/Llama-3.2-3B-Instruct-4bit \
  --repetitions 3 --acknowledge-synthetic
```

Record the exact model revision, macOS version, `pip freeze`, hardware,
cold model-load time, warm inference time, and gold-label accuracy separately.
The script checks per-span findings across runs but cannot establish full
reproducibility, model safety, GPU utilization or cost parity by itself.

### M5 Max validation, December 6, 2026

The export and native CLIs processed the checked-in four-row synthetic fixture
offline on an Apple M5 Max (40 GPU cores, 128 GiB, macOS 27.2.1 build 26B131).
MLX reported Metal available and selected GPU 0. DuckDB selected three agent
responses and excluded the tool-result row. The original prompt elicited
explanations and all three responses parsed as abstentions. After clarifying
the single-word instruction and missing-evidence rule, the strict parser
produced these findings.

| Span | Evidence | Expected | Observed |
| --- | --- | --- | --- |
| span-002 | Tool returned 17, agent reported 21 | YES | YES |
| span-003 | Tool and agent both reported 5 | NO | NO |
| span-004 | Agent claimed success without a tool result | ABSTAIN | ABSTAIN |

All four passes produced identical findings. Model initialization in a fresh
process with locally cached weights took 1.466 s. The first three-candidate
analysis took 0.435 s. Subsequent passes took 0.246, 0.245 and 0.245 s.
These elapsed times include SQL, classification and findings output. In a
separate instrumented run, the two DuckDB queries including fetch took
1.3–1.4 ms warm. The three MLX evaluator calls including tokenization and
device synchronization took 242.1–244.3 ms warm. These are host wall times.
The three labels served as development fixtures. Accuracy on independent data,
production-scale latency and Quail CUDA execution remain unmeasured.

Reproduce from the repository root with Python 3.12.13 and the local snapshot of
`mlx-community/Qwen3-Coder-30B-A3B-Instruct-4bit` at revision
`6e302ea604ad9ab206367e2c501d1571023e7b6d`. Fixture SHA-256 is
`1997c7176650964a7f82b1f698370e0ca53b271107a877d34d21f0d9b0c42e9e`.

```sh
python3.12 -m venv .venv-analytics
. .venv-analytics/bin/activate
pip install -r analytics/requirements-m5-validation.txt
export HF_HUB_OFFLINE=1
export LOGGIFY_TEST_MLX_MODEL="$HOME/.cache/huggingface/hub/models--mlx-community--Qwen3-Coder-30B-A3B-Instruct-4bit/snapshots/6e302ea604ad9ab206367e2c501d1571023e7b6d"
python -m unittest discover -s analytics -v
python -m analytics.benchmark_native --tenant synthetic \
  --synthetic-jsonl analytics/fixtures/synthetic_trace.jsonl \
  --model "$LOGGIFY_TEST_MLX_MODEL" --repetitions 4 --acknowledge-synthetic
```

Both adapters recheck the complete projection on input. JSONL has a 32 KiB
serialized line limit and requires unique keys and trace/span pairs. Inputs
must be regular files of at most 512 MiB. Parquet also has a 100,000-row cap
and a 512 MiB cap on declared uncompressed row groups. Both adapters publish
owner-only output files exclusively in a caller-controlled directory. Use a
private directory tree on a filesystem that supports hard links.

Quail evaluation requires an explicit tenant. The client sends selected agent
excerpts and per-query document IDs, keeps trace identifiers locally, and
checks returned IDs before writing findings. The local Flight compatibility
check uses quail-engine 0.2.0 and its CPU oracle. CUDA model execution still
requires qualification on a supported host.
