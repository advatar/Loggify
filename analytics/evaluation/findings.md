# Engineering and governance findings

The scope is the offline adapters. The evidence includes source review,
synthetic file and identifier checks, and local execution. It does not include
a hostile multi-user host, storage administration, reviewer identity, or a
production authorization system.

| Control | Observed on the baseline | Verified change or remaining boundary |
|---|---|---|
| Tenant isolation | Export checked the declared tenant. Native SQL checked every row but reopened the input for candidate selection. Quail checked only that the file contained one tenant. | Both adapters require the intended tenant and read one bounded Parquet snapshot. Every row must match before selection or inference. Quail's CLI now requires `--tenant`. Neither adapter authenticates the person supplying that tenant. |
| Field and row validation | A malformed, excluded tool row passed native query validation. Quail checked column names and tenant count. Duplicate JSON keys and trace/span identities were accepted. | Validate exact string fields, allowed statuses/events, row identity, tenant and excerpt bounds before selection. Reject duplicate JSON keys, trace/span pairs, oversized records and malformed Parquet. |
| Data leaving the Mac | Quail registered all seven fields and the entire projection under a fixed server table name. The remote API uploads that table. | A tested provider boundary now registers only candidate excerpts and per-query opaque IDs. Each query gets its own table. Returned IDs must belong to this submission and appear only once. The Mac reconstructs the identifying fields. Native evaluation uses a local model. |
| Files, races and ownership | Default file permissions depended on umask. The Parquet exporter checked existence before writing. Simulated interruption left a partial final file. Native JSONL could also be visible during a write. | All writers stage a 0600 file in the pinned destination directory and publish with an exclusive hard link. Two competing publishers produced one complete file. An exception cleans the staging name. The OS assigns file ownership to the effective user. No durability guarantee across power loss. A killed process may leave a private staging file. |
| Path scope | Arbitrary caller-supplied paths; no tenant-to-directory mapping. | Final input symlinks, nonregular files and final output-directory symlinks are refused. Input validation and selection operate on the same Arrow table. Parent ancestors, caller-selected paths including relative traversal, filesystem ACLs and concurrent in-place writes by the owner remain trust assumptions. Run only in an operator-controlled directory tree. |
| Resource limits | Candidate cap applied after SQL filtering. Reading an entire JSON line or Parquet table could happen before checking the relevant limit. | JSONL reads at most 32 KiB plus one byte per line. Regular inputs and declared uncompressed Parquet row groups are capped at 512 MiB, with limits on footer metadata and 100,000 rows. Native SQL fetches at most limit + 1 and rejects overflow. Metadata bounds do not guarantee a hostile decoder memory ceiling. The validated Arrow snapshot consumes memory before filtering. The Quail client can receive a remote result before its IDs are checked. No server-wide quota or inference deadline. |
| Export approval and sensitive content | The CLI requires an operator flag. Allowlisted strings can contain sensitive text. | No independent approval record, identity verification, deidentification, DLP, or proof of consent. Python functions are callable directly. A file check or model verdict cannot supply authorization. |
| Model identity and provenance | A caller can supply a model ID; the loader can fetch if online. Findings contain tenant, trace, span, run, task and verdict. | This evaluation pins and hashes a local snapshot, inputs and dependency set. Runtime findings carry no authenticated model, prompt, source hash, timestamp, reviewer or approval provenance. Immutable manifests and enforced offline loading are operational requirements for any future rollout. |
| Correlation and evidence selection | Identifiers survive the native query. Tool results do not reach the per-span evaluator. | Duplicate identities now fail closed. Multiple calls and temporal context can still be lost. Aggregating by run alone would also be unsafe when evidence contradicts itself. |
| Probabilistic verdicts and actions | The evaluator passes a prompt to text generation and compares the returned string with an allowlist. Its interface exposes no tools or action dispatcher. The gateway does not import it. | The audit observes Python process/network action events during synthetic decisions. This does not certify third-party native binaries, prevent label manipulation, or establish that a YES authorizes action. No automatic governance or clinical decision. |
| Retention and deletion | Files remain at caller-selected paths. Quail keeps server-side tables and query results after disconnect. | Unique table names isolate submissions but increase retained objects until cleanup. No TTL, verified erasure, key management or server isolation proof. Temporary evaluation directories contain synthetic material only. |
| Transport and service identity | The adapter accepts loopback gRPC. The upstream client reads an optional server token. | An authenticated tunnel, verified endpoint, separate tenants, restricted host and storage policy are operator responsibilities. The native backend has no inference service. Actual Flight transport evidence is restricted to loopback with an oracle worker. |

## Regression evidence

Seven of nine initial defensive checks failed on baseline. They covered file
mode, partial publication, duplicate identities, duplicate JSON fields,
serialized line size, filtered-row validation and unexpected remote result
columns. The corrupt-file and mixed-tenant checks already passed. A separate
provider-boundary test also failed before Quail upload minimization. The
expanded suite includes same-schema foreign results, final input symlinks,
concurrent publication, metadata row limits, and Quail upload/reconstruction.

The released Quail 0.2.0 server rejected the documented `bq` dialect on the
actual adapter query. The regression ran over loopback. Switching to the
supported default dialect and AI_FILTER succeeded, after handling the
relation-qualified ID column that the server returned. The CPU oracle verifies
query submission and result correlation. It cannot evaluate model accuracy or
CUDA throughput. [Release source](https://github.com/fsdatalab/quail/tree/6db9fb1beed82719305f3a711a1bdbe4d0493f92) · [Flight server contract](https://fsdatalab.github.io/quail/docs/user-guide/server)
