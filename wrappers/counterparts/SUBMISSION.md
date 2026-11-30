## Provider

counterparts

## Repository

https://github.com/mlapeter/counterparts (source-available under BUSL-1.1). The wrapper runs the
published npm package `counterparts@0.4.2`, which is that repository's TypeScript source, run as
published under bun with no build step. It is pinned in `bun.lock` by exact version and sha512
integrity.

## Embedding model

potion-base-8M (MinishLab, MIT), a static model2vec table at 256 dimensions. It runs in-process
and needs no key and no server. The weights come as the npm package
`counterparts-model-potion@0.1.0` (data only, pinned in `bun.lock`), installed into the image at
build time. That package holds the upstream files unchanged from
https://huggingface.co/minishlab/potion-base-8M at revision
`bf8b056651a2c21b8d2565580b8569da283cab23`:

- `model.safetensors`: sha256 `f65d0f325faadc1e121c319e2faa41170d3fa07d8c89abd48ca5358d9a223de2`
- `vocab.txt`: sha256 `1394523a67ddd404a825428018c0582a6998bcfa044ecbcbf1f4d71adb94c61c`

## LLM (if applicable)

None. No model runs at write or read time. In normal use the host model (Claude, in the user's
session) writes each memory in its own words, and a nightly model pass settles contradictions.
Neither runs here, so this measures the engine alone. Each belief's text is stored word for word,
with no extraction or rewriting. Nothing is derived from the harness's labels: of the metadata
`/add` receives, only `beliefId` is read, for the id map.

## Artifact reproducibility

Not a compiled artifact: public source, pinned as follows.

- Package: `counterparts@0.4.2`, `counterparts-model-potion@0.1.0` (`bun.lock`, sha512 integrity).
  Source: tag `v0.4.2` of the repository, commit `469d66a640009e7a64761df92ee33a502d95f759`.
  Every file in the published package is identical to that commit's.
- Base images, by multi-arch index digest:
  - `oven/bun:1.3.10-slim@sha256:5d5863f35ad9b3acceee8dc134fb2b89f07831129eaeec81af2b19a23dabe3e0`
  - `python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7`
- Python packages: `requirements.txt`, every package pinned, installed with `--no-deps`.
- Benchmark commit the wrapper was written and tried against: `61a712a`.

## Network behavior

None at runtime. The store is SQLite inside the container (one per `user_id`, on a tmpfs at
`/data`), and the embedder is a local table. Local trial: the container ran with
`docker run --network none` and served `/add`, `/update`, `/search` and `/reset` normally.

Under `--network none` no call failed or slowed. The package's once-a-day update check
(registry.npmjs.org) lives in its background worker, which nothing here starts. The build fetches
from Docker Hub, the npm registry and PyPI.

## Notes

**What the wrapper does.** `counterparts_service.py` (FastAPI, port 8080) drives
`counterparts_bridge.ts`, one bun process that runs the package's own code in process. Writes go
through its MCP server (`openServer`, what its stdio entry point composes; `McpServer.call`, the
tool code Claude Code reaches). Searches go through its UserPromptSubmit hook: the door that, in
Claude Code, decides what enters Claude's context when a person sends a message. The hosted
claude.ai connector runs no such hook, so these results describe Counterparts in Claude Code only.

| endpoint | what runs |
| --- | --- |
| `POST /add` | `remember {text}`, the request's text word for word. No other field: `type`, `pinned`, `scope` and `superseded_by` are not read. |
| `PUT /update` | `remember {text, updates: <that belief's latest memory id>, how: "changed"}`: the tool's revision path. The earlier memory is kept and shown as earlier, not deleted. |
| `POST /search` | one UserPromptSubmit event with the query as the prompt, in a new session. The result is the hook's loud tier (`surfaced`, what it prints as "Came to mind") followed by its quiet tier (`footnotes`, "Quietly available"), each in the hook's own order, mapped to beliefIds and cut to `limit`. |
| `DELETE /reset` | stops the bridge, deletes every store, clears the id map |

Requests are served one at a time, in the order they arrive (see "Session turn 10" below).

**How the hook is run.** The bridge composes one event the way the package's hook entry point
does (`src/adapters/claude-code/bin/hook.ts#runHook`): the configuration through `hostConfig`, so
the product's defaults apply (the local embedder, the 9,000-byte budget); the folder's verdict
through `hookScopeVerdict`; the session's folder through `sessionScope`; `openAdapter` with the
same options; `toHookInput`; `adapter.hook("user-prompt-submit", input)`; then `deliverTurn`. A
fresh adapter is opened for each search and closed after it, as the host starts a fresh process
for each event. What the entry point does besides is not done here, and none of it decides what
is shown: the plugin preamble (this is not the plugin), a marker file beside the configuration,
the claim that keeps two wirings from both answering (there is one here), the process log, and
writing stdout. The configuration file is `{"dataDir": <store>, "timeZone": "UTC"}`: every
recall setting is the package's default.

**The ids are the hook's own decision.** They are `HookResult.surfaced` and `.footnotes`, the
lists the hook also writes to its `recall.decision` row in the store, never read back from the
text it prints. We checked that the in-process call and the real entry point agree. The prompts
were the 12 session-suite messages and the 72 single-turn queries for the main user, 84 in all
(the one other-user query and the empty ones were not run). On a copy of a seeded store, the
real entry point recorded the same ids, in the same order, as the in-process call for all 84.
It ran as Claude Code runs it: `bun bin/hook.ts`, the event JSON on stdin, one process per
prompt.

**Latency: the hook runs in process here.** The wrapper calls the hook inside its long-lived
bridge process. In the product, each prompt event starts a new process, which costs more: about
190 ms median per prompt on our machine, against about 8 ms in process. We measured it on an
arm64 Mac, timing those 84 runs of the real entry point from process start to exit. The
harness's published latency is therefore the hook's own work, without that start-up cost.

**The event's environment** is set by the bridge, not inherited: a person at a terminal
(`CLAUDE_CODE_ENTRYPOINT=cli`, `CLAUDE_CODE_SESSION_ATTENDED=1`), in the session's folder
(`CLAUDE_PROJECT_DIR` and the payload's `cwd`). The service starts the bridge without any
`CLAUDE*` variable from its own environment.

**Sessions (disclosed: the harness names none).** The hook keeps per-session state. A session is
not shown the same memory twice, and a session is not handed memories it wrote itself, since they
are already in its context. So:
- Every write comes from one writer session.
- Every `/search` is a new session that has written nothing and been shown nothing.
- No SessionStart runs before the prompt. The benchmark asks what enters context for one message,
  and a SessionStart would add the wake, a second door whose ids would not be returned. We checked
  once with a SessionStart first: the real entry point, before each of the same 84 prompts. It changed
  no result. On these stores the wake has no briefing yet, since that needs a session boundary
  that has run.

A search therefore answers as the first message of a session would. Within a real session, a
memory shown at one turn would not be shown again at the next. The stores here hold 35 young beliefs (34
for the main user), each written by one writer session, and every search is a first prompt, so
behaviour that develops on an older store is mostly not exercised.

**Both tiers are returned, loud first.** The hook prints two tiers.
- The loud tier is headed "Came to mind:" and gives each memory's words.
- The quiet tier is headed "Quietly available (may be relevant; expand an id with recall before
  citing one):". Each of its entries is one clipped line with the memory's id.
- 0.4.2 changed only that header's wording, as a trial. Through 0.4.1 it read "Quietly available
  (ignorable; expand an id with recall before citing one):". Which memories land in each tier
  did not change, and the ids here match 0.4.0's.

The wrapper returns both tiers, the loud one first. Most returned results come from the quiet
tier, and returning the loud tier alone would return far fewer results. In the single-turn
suite most correct hits arrive in the quiet tier (in the session suite, about half), so how a
scorer counts that tier decides the number. Each result carries its tier in `metadata.tier`
(`loud` or `quiet`) beside `rank`. The `memory` field returns the full stored text, even for a
quiet-tier hit, whose line in the hook's output is clipped.

Most searches return one or two beliefs, and some return none. That is the hook's own bar, not
a wrapper cut.

**Scope** is accepted and ignored. Counterparts keeps one memory per person, and every session
here (writer and searches) runs in one folder. So a folder-dependent default of the hook, a
higher bar (x1.25) for another folder's work, never applies. Mapping each scope string to a
folder of its own would make it apply. That is not done here.

**beliefId.** Counterparts has no metadata round-trip, so the wrapper keeps an in-process map from
memory id to beliefId, filled at `/add` and `/update` and cleared on `/reset`. A belief written
twice (a re-add, or an update) is listed once, at its best rank.

**Not done, on purpose:**
- no score threshold
- no reranking
- no filter on `scope`, `type`, `pinned` or `superseded_by`
- no padding to `limit`
- no fallback to another door when the hook shows nothing
- nothing keyed on benchmark ids or fixture content

The hook exposes no numeric score, so each result carries `rank` and `tier` (`loud` or `quiet`)
and no `score`.

**Order and clock.** The hook's prompt path reinforces nothing when it shows a memory.
Reinforcement comes from a later use, which needs a reply. Its other learning needs ratings,
which nothing here gives, and its gate state is per session. So results do not depend on case
order or on earlier runs. In the local trial, the same ids came back, in the same order:
- across repeated runs without reseeding;
- with the single-turn cases shuffled;
- with the session suite run on the store the single-turn run seeded (the README's flow), apart
  from session turn 10 (below).

The prompt path does not read time words. A run with the clock moved to a different weekday and
hour gave the same ids for every case and turn. The shuffled and clock-moved runs were made on
0.4.0. The 0.4.2 runs, on another weekday and hour, gave the same ids as 0.4.0 for every case and
turn.

**Session turn 10.** At `src/session-retrieval.external.eval.test.ts:381`, turn 9's
`adapter.updateBeliefAliases(...)` is not awaited. So its `PUT /update` (adding the alias
`allkeys-lru` to `b-redis-code`) and turn 10's `POST /search` are in flight together. Turn 10's
question names only the new alias, so it finds `b-redis-code` only if the update is served first.
- The harness sends the search about 0.2–0.5 ms after the update (timed in the harness).
- An earlier version of this service could serve the search first anyway. Each request waited in
  a worker thread for a plain lock, which does not go to the first waiter, and the two threads
  started within the same tenth of a millisecond. On fresh Docker containers under the README's
  flow, turn 10 came back empty in 11 of 19 runs. With the session suite seeding the store
  itself, it never came back empty in 14 runs. We did not find why the two flows differ. The
  service handled the two requests the same way in both, and the harness sent them as far
  apart in both.
- The service now serves requests strictly in arrival order (`asyncio.Lock`, first come, first
  served). It does not wait for pending updates or hold back any search.
- Since then, the update has entered the service 0.5–1.2 ms ahead of the search in every run we
  timed, and turn 10 has found `b-redis-code` on every fresh container we tried.
- It still depends on the update arriving first. The harness does not guarantee that, so a run
  over another network path could still see turn 10 empty.

**Known limits of the engine alone on this suite:**
- Open questions are served like any memory.
- Nothing in what the wrapper writes says which belief replaces which, so a query naming an old
  term can find the old belief. On these suites the hook did not show a superseded belief in any
  session turn. In the single-turn suite it did, for example `b-sqlalchemy-superseded` and
  `b-linting-v0`.
- Some questions surface nothing because every candidate stays under the hook's bar (its
  decision reason `all-gated`). Examples: the short Redis questions ("What are we using Redis
  for?", where the best candidate scored 6.13 against its bar of 7.30) and "how does kube schedule
  pods". "What does the protagonist want" surfaces only a pinned belief, which the harness drops.
- Compound questions naming many entities surface fewer than all of them.

**Proposed `providers.config.json` entry:**

```json
"counterparts": {
  "envVar": "COUNTERPARTS_URL",
  "defaultUrl": "http://localhost:8080",
  "seedDelayMs": 100,
  "beliefToText": "canonical_name_aliases",
  "supportsUpdate": true
}
```

Writes and their vectors are synchronous, so no wait after seeding is needed.
