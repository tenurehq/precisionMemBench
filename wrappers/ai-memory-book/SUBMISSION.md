## Provider

AI-Memory-Book 0.13.0 (native lexical retrieval, Python reference backend).

## Repository

https://github.com/Afloat16/AI-Memory-Book

Provider source commit: `38c4b88d9efb908f879e18f7a097aa8bbe15e8a9`.
Readable service source: `ai_memory_book_service.py`, SHA-256
`667ad0851a83196578e62fad3de80da071565f6c49834a73b97995cd7f217307`.

## Embedding model

None. The provider uses its existing SQLite lexical retrieval implementation.

## LLM (if applicable)

None. Neither ingestion nor retrieval requires a language model or API key.

## Artifact reproducibility

This is a public-source build, not a compiled-only artifact. `source-manifest.json`
lists every selected provider source file with its byte length and SHA-256.
`fetch_source.py` downloads those files from the exact public commit and checks
all bytes before creating the source tree. It does not download the repository
archive, history, or benchmark reports. The full selected `src/memory_book`
tree and packaging/license files are retained in the image.

The Dockerfile pins the Python 3.12 Linux amd64 base image by its immutable OCI
index digest. `runtime-lock.json` also records the amd64 child-manifest digest.
All 13 runtime dependencies are pinned by version and exact compatible wheel
SHA-256 in `requirements.lock`; `dependency-lock.json` records PyPI source URLs.
The build uses binary wheels only, disables dependency auto-resolution, and
runs `pip check`. No source-build compiler or unpinned OS package is installed.
The frozen service's hash and the provider source tree are checked in the image.

There are no external infrastructure containers. Compose builds the local
service entirely from the pinned source/dependency inputs above. It does not
reference a mutable third-party service image. The evaluation receipt records
the actual built image ID; authors can build the same source wrapper themselves.

Benchmark protocol commit: `61a712a1754e7d27b6dee42da32a2c214b003ece`.
The companion provider registration is in `providers_config.json`. Merge that
entry into the benchmark's existing provider map, retaining the other entries.
No benchmark runner, fixture, or scorer changes are required.

## Network behavior

Build time fetches public pinned source files from `raw.githubusercontent.com`,
the pinned Python image from Docker Hub, and exact wheels from PyPI's normal
package download hosts. Runtime uses no embedding endpoint, LLM endpoint,
telemetry client, hosted memory API, or model download. The service accepts
HTTP requests from the local benchmark harness on port 8080. No credentials or
environment variables are required; `AI_MEMORY_BOOK_URL` is an optional harness
URL override, not an inference setting.

## Notes

The wrapper only translates `/add`, `/search`, and `/reset` into the public
`MemoryBook` API. It adds no ranking threshold, reranker, query expansion,
benchmark-ID condition, precomputed answer, or benchmark-environment detector.
Only the runner-supplied `text` is ingested. `beliefId` remains an opaque output
mapping key and is not copied into searchable text. Original returned page
order, scores and excerpts are preserved; repeated pages for one belief retain
the first native hit without backfilling other candidates.

Native constructor defaults are unchanged: adaptive segmentation, 900-character
maximum pages, 400-character minimum pages, and similarity threshold 0.12.
Search forwards the query, native user-project/chapter filters and requested
limit; the native 2400-character budget, book strategy, automatic temporal
handling, and cache remain unchanged. Limits 0 through 50 are supported; higher
limits are rejected, and a native character budget may yield fewer results.

Each user maps to an independent native project; a supplied single-string scope
maps to a native chapter and filters before candidate selection. Missing add
scope creates a distinct unscoped chapter; missing search scope searches all
chapters of that user. Scope arrays, objects and explicit null are rejected.
`supportsMultiScope=false` lets the unmodified runner split multi-scope searches.
`supportsUpdate=false` lets it update aliases by re-sending `/add` with the same
ID and updated text. The separate aliases array and optional type/pinned/
superseded metadata are not interpreted by the wrapper. It does not add type
routing, relation expansion, pinning or supersession classification.

One service process owns its fresh temporary archive and ID map; run one worker.
Requests are serialized with a process lock and each opens its own SQLite
connection. `/add` completes after indexing. `/reset` clears every user and map.
Restarting the service requires reseeding. No existing personal archive is used.

To build and start from this directory:

```bash
docker compose up --build --detach --wait
```

Run the two upstream suites independently using Node 24.22.3 and the pinned
upstream `npm ci` dependencies. An assertion failure is a measured failure;
do not skip the session suite because the single-turn suite returned nonzero.
`run_official.py` provides this orchestration plus completeness checks without
changing either official scoring implementation.

That controller is a reproduction helper for a separate clean checkout whose
HEAD is exactly the pinned benchmark commit. It deliberately rejects a later
fork HEAD containing this submission. Maintainers running their current
checkout can instead invoke the unchanged official suites directly, separately:

```bash
MEMORY_PROVIDER=ai-memory-book RESEED=true node node_modules/ava/entrypoints/cli.js --timeout 10m src/retrieval.external.eval.test.ts
MEMORY_PROVIDER=ai-memory-book RESEED=true node node_modules/ava/entrypoints/cli.js --timeout 10m src/session-retrieval.external.eval.test.ts
```

No official rank is claimed by this submission package. Maintainers produce
and publish their own evaluation results under the official submission rules.
