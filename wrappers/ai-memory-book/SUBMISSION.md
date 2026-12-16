## Provider

AI-Memory-Book 0.14.0.dev1 (topic recall, Python reference backend).

## Repository

https://github.com/Afloat16/AI-Memory-Book

Development snapshot pinned at `23cc46f55faa228ea8d5fca94ec7df01918e599e`.
Readable service in `ai_memory_book_service.py`, SHA-256
`3f810ad229637210dd77dbbed941384663dd7468dc99091c1a4ca6c90df20641`.

## Embedding model

None. The provider uses its existing SQLite lexical retrieval implementation.

## LLM (if applicable)

None. Neither ingestion nor retrieval requires a language model or API key.

## Artifact reproducibility

This image builds from reviewed public source. `source-manifest.json`
lists every selected provider source file with its byte length and SHA-256.
`fetch_source.py` downloads those files from the exact public commit and checks
all bytes before creating the source tree. It does not download the repository
archive, history, or benchmark reports. The full selected `src/memory_book`
tree and packaging/license files are retained in the image.

The Dockerfile pins the Python 3.12 Linux amd64 base image by its immutable OCI
index digest. `runtime-lock.json` also records the amd64 child-manifest digest.
All 13 runtime dependencies are pinned by version and exact compatible wheel
SHA-256 in `requirements.lock`. `dependency-lock.json` records PyPI source URLs.
The build uses binary wheels only, disables dependency auto-resolution, and
runs `pip check`. No source-build compiler or unpinned OS package is installed.
The frozen service's hash and the provider source tree are checked in the image.

There are no external infrastructure containers. Compose builds the local
service entirely from the pinned source/dependency inputs above. It does not
reference a mutable third-party service image. The evaluation receipt records
the actual built image ID. Authors can build the same source wrapper themselves.

Benchmark protocol pinned at `61a712a1754e7d27b6dee42da32a2c214b003ece`.
This PR includes the provider registration in the root provider map.
The standalone entry is in `providers_config.json` for a clean upstream checkout.
No benchmark runner, fixture, or scorer changes are required.

## Network behavior

Build time fetches public pinned source files from `raw.githubusercontent.com`,
the pinned Python image from Docker Hub, and exact wheels from PyPI's normal
package download hosts. Runtime uses no embedding endpoint, LLM endpoint,
telemetry client, hosted memory API, or model download. The service accepts
HTTP requests from the local benchmark harness on port 8080. No credentials or
environment variables are required. `AI_MEMORY_BOOK_URL` is an optional harness
URL override, not an inference setting.

## Notes

The wrapper only translates `/add`, `/search`, and `/reset` into the public
`MemoryBook` API. It adds no ranking threshold, reranker, query expansion,
benchmark-ID condition, precomputed answer, or benchmark-environment detector.
Only the runner-supplied `text` enters the native full-text index. `beliefId` remains an opaque output
mapping key and is not copied into searchable text. Original returned page
order, scores and excerpts are preserved. Repeated pages for one belief retain
the first returned hit without backfilling other candidates.

Native construction uses adaptive segmentation, 900-character
maximum pages, 400-character minimum pages, and similarity threshold 0.12.
Search forwards the query, native user-project/chapter filters and requested
limit. The native 2400-character budget, book strategy, automatic temporal
handling, and cache remain unchanged. Limits 0 through 50 are supported. Higher
limits are rejected, and a native character budget may yield fewer results.

Each user maps to an independent native project. A supplied single-string scope
maps to a native chapter and filters before candidate selection. Missing add
scope creates a distinct unscoped chapter. Missing search scope searches all
chapters of that user. Scope arrays, objects and explicit null are rejected.
`supportsMultiScope=false` lets the unmodified runner split multi-scope searches.
`supportsUpdate=false` lets it update aliases by re-sending `/add` with the same
ID and updated text. The wrapper forwards the optional `aliases` array as
session label hints. An omitted array on a replacement clears previous hints.
Type, pinned and supersession metadata remain unused. The wrapper performs
no ranking or selection beyond keeping one result per belief.

The provider's explicit [topic lookup policy](https://github.com/Afloat16/AI-Memory-Book/blob/23cc46f55faa228ea8d5fca94ec7df01918e599e/docs/topic-recall.md)
selects a subset of native excerpts. It normalizes words, drops generic
request language and separates explicit topics. A label can count only when
its nonempty normalized word set appears in both the query part and the
visible excerpt. For each project and topic, it prefers more distinct label
words and then more matching content words. Positive ties survive in native
order with original scores. There is no numerical score cutoff, candidate
overfetch, or post-processing specific to the benchmark. The default provider
API is unchanged. The optional view may omit paraphrases, inflections and
important but less literal alternatives. Public development data informed
the evaluation. All scores must come from the organizers.

The pinned upstream session runner invokes its asynchronous alias update
without awaiting completion. An immediately following search can overlap
that write. The service serializes calls in acquisition order. This wrapper
does not alter the runner or compensate for the order of concurrent requests.

One service process owns its fresh temporary archive and ID map. Run one worker.
Requests are serialized with a process lock and each opens its own SQLite
connection. `/add` completes after indexing. `/reset` clears every user and map.
Restarting the service requires reseeding. No existing personal archive is used.

Run this command from the wrapper directory.

```bash
docker compose up --build --detach --wait
```

Run the two upstream suites independently using Node 24.22.3 and the pinned
upstream `npm ci` dependencies. An assertion failure is a measured failure.
Do not skip the session suite because the single-turn suite returned nonzero.
`run_official.py` provides this orchestration plus completeness checks without
changing either official scoring implementation.

That controller requires a separate clean checkout whose
HEAD is exactly the pinned benchmark commit. It deliberately rejects a later
fork HEAD containing this submission. Maintainers running their current
checkout can instead invoke the unchanged official suites directly, separately.

```bash
MEMORY_PROVIDER=ai-memory-book RESEED=true node node_modules/ava/entrypoints/cli.js --timeout 10m src/retrieval.external.eval.test.ts
MEMORY_PROVIDER=ai-memory-book RESEED=true node node_modules/ava/entrypoints/cli.js --timeout 10m src/session-retrieval.external.eval.test.ts
```

No official rank is claimed by this submission package. Maintainers produce
and publish their own evaluation results under the official submission rules.
