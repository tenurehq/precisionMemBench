## Provider

Ledger (agents-memory-ledger)

## Repository

https://github.com/liwangcc/agents-memory-ledger (MIT). Pinned by `LEDGER_COMMIT` in the Dockerfile.

## Embedding model

BAAI/bge-m3 (1024d), revision `5617a9f61b028005a4858fdac845db406aefb181`, with Ledger's recall reranker:
Qwen/Qwen3-Reranker-0.6B (revision `e61197ed45024b0ed8a2d74b80b4d909f1255473`) plus the recall LoRA bundled in the
repository (`models/recall-lora/adapter.safetensors`). Suggested display name: `Ledger (bge-m3 + Qwen3-Reranker-0.6B)`.

## LLM (if applicable)

None. Ledger stores the text it is given; nothing is extracted or rewritten by an LLM, at ingestion or at search.

## Artifact reproducibility

Built from public source: the repository at `LEDGER_COMMIT`, models pinned by Hugging Face revision, Python packages
pinned in the Dockerfile, base image pinned by digest (the one the mem0 reference uses). No compiled artifact.

## Network behavior

Build time: GitHub (the repository), PyPI and download.pytorch.org (packages), Hugging Face (the two models).
Run time: none. `HF_HUB_OFFLINE=1`; no LLM endpoint, embedding service, telemetry or API key.

## Notes

- `/add` stores the given text as one Ledger fact (title: its first 40 characters, cut at a space). `/search` returns
  the facts Ledger itself shows in full before a turn (`/v1/recall`, a fresh session per query), in Ledger's order,
  cut only at the harness's `limit`. The wrapper adds no threshold, ranking, filtering or benchmark-specific logic:
  returning fewer results, or none, is Ledger's own recall gate.
- `scope` is not a Ledger concept and is ignored, as in the mem0 wrapper. Each `user_id` gets its own Ledger store
  (Ledger is one person's local memory); a user with no store gets no results. `/update` is not implemented
  (`supportsUpdate: false`).
- `/wait` (`waitAfterSeed: true`) returns once the sidecar has embedded every stored fact.
- CPU only. Each store loads its models when first used, about a minute on a laptop CPU, so the first `/add` after
  `/reset` is slow; `recall.semantic_timeout_ms` is 7000 (Ledger's maximum) so the CPU reranker is not cut off.
- Requested `providers.config.json` entry:
  `"ledger": {"envVar": "LEDGER_URL", "defaultUrl": "http://localhost:8080", "seedDelayMs": 100,
  "beliefToText": "canonical_name_aliases", "supportsUpdate": false, "waitAfterSeed": true}`
- We ran both suites against this image locally (benchmark commit `61a712a`) to check the wrapper: every `/add`
  stored, every `/search` answered without a degraded recall, and two runs returned identical results.
