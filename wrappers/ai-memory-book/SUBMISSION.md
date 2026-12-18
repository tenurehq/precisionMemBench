## Provider

AI-Memory-Book 0.14.0.dev1 (named recall, Python reference backend).

## Repository

https://github.com/Afloat16/AI-Memory-Book

Development snapshot pinned at `aeb81a1e6021219d57b400f06710dee8f674cbd5`.
Readable service in `ai_memory_book_service.py`, SHA-256
`14d998c53ecffe5e64ebc9748c7b882a4beac66df07ce42df3b3249d9522534d`.

## Embedding model

None. SQLite stores the notes. The provider's Python named lookup scans
the authorized project export in memory and matches terms after scope filtering.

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
The only indexed message text comes from the supplied note. The original belief ID
stays in an opaque map. A session with the same ID replaces its previous
text and label hints. Missing aliases clear old hints.

Each user maps to one project. A supplied scope maps to a task identifier
and is filtered before matching. A missing search scope searches all user
tasks. Scope arrays, objects and explicit null are rejected. The registered
adapter lets the upstream runner handle multi-scope searches and updates.

The public [named lookup](https://github.com/Afloat16/AI-Memory-Book/blob/aeb81a1e6021219d57b400f06710dee8f674cbd5/docs/named-recall.md)
reads the in-memory project export from SQLite. It is designed for small,
named notes and reads the first token as a canonical identifier. Dotted and
hyphenated symbols and caller aliases corroborated in the text can match.
Exact terms precede one-letter insertion, deletion or adjacent transposition
matches in alphabetic words of at least four letters. For each query word
it prefers longer matches and then explicit aliases. It skips notes with
English markers of unresolved or superseded status. No hidden metadata
or fixture keys enter the search. Pinned, type and supersession metadata
are unused. This view scans the full user export and can consume significant
memory. It can miss paraphrases, accept ambiguous spellings, or misread a
past or pending state. The public examples informed the English markers
and matching choices. The wrapper returns full selected source messages,
scores and order as provided by the named lookup. Counts up to 50 are
supported. There is no text clipping in this API.

The pinned upstream session runner invokes its asynchronous alias update
without awaiting completion. An immediately following search can overlap
that write. The service queues requests in lock acquisition order before
dispatch to worker threads. This wrapper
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
