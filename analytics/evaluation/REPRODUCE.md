# Reproduce the local qualification

Use a private working directory on an Apple Silicon Mac, the pinned MLX
snapshot already cached, and synthetic inputs only. Run the GPU steps serially.
The repository's December 6 dependency file contains the exact native packages.
The measured host used CPython 3.12.13, DuckDB 2.0.1, PyArrow 26.0.1, MLX and
mlx-metal 0.32.5, mlx-lm 0.32.2, and transformers 5.26.0.

## Setup and verify

Run in the issue branch checkout that contains this report. `base` below is a
temporary copy of the validated commit with only the evaluation harness
overlaid. This preserves the baseline SQL and exporter during reproduction.

```sh
repo="$PWD"
d=$(mktemp -d)
uv venv --python 3.12.13 "$d/env"
uv pip install --python "$d/env/bin/python" -r analytics/requirements-m5-validation.txt
. "$d/env/bin/activate"
export PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
export LOGGIFY_TEST_MLX_MODEL="$HOME/.cache/huggingface/hub/models--mlx-community--Qwen3-Coder-30B-A3B-Instruct-4bit/snapshots/6e302ea604ad9ab206367e2c501d1571023e7b6d"
uv pip freeze --python "$VIRTUAL_ENV/bin/python" | diff - analytics/requirements-m5-validation.txt
python - <<'PY'
import hashlib, json, os
from pathlib import Path
import mlx.core as mx
root = Path(os.environ["LOGGIFY_TEST_MLX_MODEL"])
expected = json.loads(Path("analytics/evaluation/metrics.json").read_text())["model_files_sha256"]
for name, digest in expected.items():
    with (root/name).open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == digest, name
print(mx.default_device(), mx.metal.is_available(), mx.device_info())
PY
mkdir "$d/base"
git archive 5a0de3c98bae56b5b3f6ba98177c0c4aa7a40c24 | tar -x -C "$d/base"
mkdir -p "$d/base/analytics/evaluation"
cp analytics/evaluation/*.py analytics/evaluation/dataset_manifest.json "$d/base/analytics/evaluation/"
python -m analytics.evaluation.corpus "$d/data" > "$d/manifest.json"
diff analytics/evaluation/dataset_manifest.json "$d/manifest.json"
```

The measured baseline checkout was clean and equalled the remote PR head.
The existing Node dependencies, Swift toolchain and machine-local Dart SDK
were used. For a fresh checkout install Node dependencies with `npm ci`.
For this host the Dart command prepended
`$HOME/fvm/versions/3.44.2/bin/cache/dart-sdk/bin` to PATH.

```sh
cd "$d/base"
python -m unittest discover -s analytics -v
npm ci && npm run build && npm test
python -m unittest discover -s scripts/evidence -v
swift test --package-path sdk/swift
(cd sdk/dart && dart pub get --enforce-lockfile && dart test)
python -m analytics.benchmark_native --tenant synthetic \
  --synthetic-jsonl analytics/fixtures/synthetic_trace.jsonl \
  --model "$LOGGIFY_TEST_MLX_MODEL" --repetitions 4 --acknowledge-synthetic
```

## Baseline scale, blinded inference and separate experiments

```sh
for n in 100 1000 10000; do
  python -m analytics.evaluation.scale "$n" "$d/scale-$n.json" || break
done
python -m analytics.evaluation.score "$d/data" "$d/predictions.jsonl" --infer > "$d/accuracy.json"
python -m analytics.evaluation.experiments "$d/experiments.json"
```

Each scale process generates a deterministic JSONL, exports Parquet, loads the
pinned model, runs the native SQL and model loop and writes every finding.
Input generation is outside the wall timer. The timer includes export,
initialization, DuckDB, inference and publication. GPU sampling reads
`ioreg -r -c IOAccelerator -d 1` every two seconds during analysis. It measures
the entire device, including other programs. CPU percentage uses process CPU
time divided by wall time, so 100% is one logical core. Peak RSS and MLX
allocation high water marks overlap. They must be reported separately.
Per-candidate nearest-rank percentiles cover the evaluator call. Token encoding
is timed inside generation. Generation less encoding still includes decoding
and Python overhead. SQL clocks include execute and fetch. Snapshot validation,
connection setup and table registration are outside those SQL clocks.

One fresh process per size avoids a prior model instance. File pages can remain
in the OS cache. The reload experiment deletes the model and clears the MLX
allocator cache within one process. No system-wide cache purge or reboot was
performed. Batch, ordering and KV timings start with pretokenized input.
The identical-text experiment tokenizes cache misses. Compare output digests
before interpreting any timing improvement.

The score command passes only the projection's candidate excerpts to the
unchanged prompt. It verifies both dataset hashes, records exact per-trace
verdicts and flags malformed completions without retaining raw model text.
The retained predictions can be rescored **without loading a model**.

```sh
cd "$repo"
python -m analytics.evaluation.score "$d/data" analytics/evaluation/predictions.jsonl
python -m unittest discover -s analytics -v
python -m analytics.evaluation.score "$d/data" "$d/final-predictions.jsonl" --infer > "$d/final-accuracy.json"
cmp "$d/predictions.jsonl" "$d/final-predictions.jsonl"
for n in 100 1000 10000; do
  python -m analytics.evaluation.scale "$n" "$d/final-scale-$n.json" || break
done
python -m analytics.evaluation.context "$d/data" "$d/predictions.jsonl" > "$d/context.json"
```

The last command is a separate, paired diagnostic. It exposes the existing
synthetic sibling observations to the evaluator without changing any labels
or prompt instructions. Per-case labels and challenge targets were already
committed at `f7edc90`. The unmodified baseline predictions remain the primary
accuracy result. Run times and system utilization will vary.

## Quail loopback compatibility

Use a separate environment because the release pins different dependencies.
The released upstream test fixture starts a real server bound to 127.0.0.1,
with an oracle worker running on CPU and a fixture tokenizer. Its H100 device
name is test configuration. The oracle output has no meaning as model accuracy.

```sh
uv venv --python 3.12.13 "$d/quail-env"
uv pip install --only-binary=:all: --python "$d/quail-env/bin/python" \
  quail-engine==0.2.0 pytest==9.2.0 torch==2.15.0
git clone --branch v0.2.0 --depth 1 https://github.com/fsdatalab/quail "$d/quail-release"
git -C "$d/quail-release" rev-parse HEAD
QUAIL_TEST_REPO="$d/quail-release" HF_HUB_OFFLINE=1 \
  "$d/quail-env/bin/python" -m analytics.evaluation.quail_transport
```

The release source checkout used commit
`6db9fb1beed82719305f3a711a1bdbe4d0493f92`. Current upstream source inspection
also covered `d2e33619b3da3cec397c92d3ec28c2f6130adde0`. The remote API calls
checked were Session construction, provider registration, SQL submission,
watch, result and collect.
