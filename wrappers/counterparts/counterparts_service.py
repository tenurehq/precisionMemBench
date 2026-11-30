"""PrecisionMemBench wrapper for Counterparts (https://github.com/mlapeter/counterparts, npm `counterparts`).

Counterparts is a local MCP memory server for Claude over SQLite with a local static embedder
(potion-base-8M). This wrapper runs the engine alone: no model writes, rewrites or reranks anything.

  /add     -> the MCP tool `remember {text}`, the text word for word. Of the metadata, only
              `beliefId` is read (for the id map); no other label is used
  /update  -> `remember {text, updates: <the belief's latest memory id>, how: "changed"}`, the tool's
              own revision path (the earlier memory stays, shown as earlier, faded once)
  /search  -> the UserPromptSubmit hook, the door that decides what enters Claude's context for a
              message: the query is the prompt, in a fresh session. Its loud tier ("Came to mind",
              `surfaced`) first, then its quiet tier ("Quietly available", `footnotes`), each in the
              hook's own order, mapped to beliefIds and cut to `limit`
  /reset   -> stop the engine, delete every store, clear the id map

Both doors are reached through counterparts_bridge.ts, under bun, in process: writes through the
published package's own MCP server (`McpServer.call`, the code Claude Code reaches over stdio),
searches through the hook as the package's hook entry point composes it for one event
(`bin/hook.ts#runHook`). The ids are the hook's own decision record, not read from its text.

Requests are served one at a time, in the order they arrive.

Sessions: every write comes from one writer session; every search is a new session. The harness
names no session, and the hook remembers per session what it already showed (a session is not shown
a memory twice) and skips what that session wrote itself (already in its context). One store per
user_id. Counterparts has no metadata round-trip, so the beliefId map lives here (memory id ->
beliefId), cleared on /reset.

What is not done here, on purpose: no score threshold, no filtering of results by scope, type,
pinned or superseded_by, no reranking, no padding, no fallback to another door when the hook shows
nothing. `scope` is accepted and ignored: Counterparts keeps one memory per person, every session
here runs in one folder, so a folder-dependent default of the hook (a higher bar for another folder's
work) never applies.
The hook exposes no numeric score, so results carry `rank` and `tier` and no `score`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import asyncio
import threading
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
BUN = os.environ.get("COUNTERPARTS_BUN") or shutil.which("bun") or "bun"
PKG = os.environ.get("COUNTERPARTS_PKG") or str(HERE / "node_modules" / "counterparts")
BRIDGE = os.environ.get("COUNTERPARTS_BRIDGE") or str(HERE / "counterparts_bridge.ts")
# where the stores live: a container volume or a temp dir, never a person's own memory
DATA_ROOT = os.environ.get("COUNTERPARTS_DATA_ROOT") or tempfile.mkdtemp(prefix="counterparts-pmb-")
VERSION = os.environ.get("COUNTERPARTS_VERSION", "0.4.2")


class BridgeError(RuntimeError):
    pass


class Bridge:
    """One counterparts_bridge.ts process holding every user's store, line-JSON over stdio."""

    def __init__(self) -> None:
        got = json.loads((Path(PKG) / "package.json").read_text(encoding="utf-8"))["version"]
        if got != VERSION:
            raise BridgeError(f"counterparts at {PKG} is {got}, this wrapper pins {VERSION}")
        Path(DATA_ROOT).mkdir(parents=True, exist_ok=True)
        # The host's own variables are left out (a Claude Code shell sets several): the bridge
        # names the event's environment itself, so a run reads the same wherever it runs.
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        env["COUNTERPARTS_REQUIRE_EXPLICIT_DIR"] = "1"
        self.proc = subprocess.Popen(
            [BUN, BRIDGE, PKG, DATA_ROOT],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr,
            text=True, encoding="utf-8", env=env, cwd=DATA_ROOT,
        )
        self.n = 0
        hello = self.proc.stdout.readline()
        if not hello or not json.loads(hello).get("ready"):
            raise BridgeError(f"bridge did not start (exit {self.proc.poll()}): {hello[:200]}")

    def send(self, req: dict) -> dict:
        self.n += 1
        self.proc.stdin.write(json.dumps({"id": self.n, **req}) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise BridgeError(f"bridge died (exit {self.proc.poll()})")
        out = json.loads(line)
        if not out.get("ok"):
            raise BridgeError(out.get("error", "bridge error"))
        return out

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.proc.kill()
            self.proc.wait()


# One lock around the bridge and the maps: the harness sends a multi-scope case's searches at once.
lock = threading.Lock()
bridge: Bridge | None = None
# per user: memory id -> beliefId, and beliefId -> its latest memory id (for /update)
belief_of: dict[str, dict[str, str]] = {}
latest_of: dict[str, dict[str, str]] = {}
text_of: dict[str, dict[str, str]] = {}
# searches since the last reset: each one is its own session
searches = 0

# Every session, the writer and each search, runs in the same folder: Counterparts keeps one memory
# per person, and the benchmark's scope is not mapped to a folder (see the module docstring).
FOLDER = "project"
# The session every write comes from. Never a session that searches, so a search is not a session
# that wrote what it is shown (the hook skips those as already in context).
WRITER = "pmb-writer"


def _bridge() -> Bridge:
    global bridge
    if bridge is not None and bridge.proc.poll() is not None:
        # the bridge died (the error that killed it is on stderr): its stores are on disk, so a new
        # one opens them again
        print(f"counterparts: bridge exited ({bridge.proc.returncode}); starting a new one", file=sys.stderr)
        bridge = None
    if bridge is None:
        bridge = Bridge()
    return bridge


def _tool(user: str, args: dict) -> dict:
    return _bridge().send({"op": "tool", "user": user, "session": WRITER, "folder": FOLDER,
                           "tool": "remember", "args": args})


def _remember(user: str, belief_id: str, args: dict) -> dict:
    out = _tool(user, args)
    data = out.get("structured") or {}
    mem_id = data.get("id") if data.get("stored") else None
    if not mem_id and data.get("reason") == "duplicate-content":
        # the same words twice: the memory that already holds them is this write's
        mem_id = next((m for m, t in text_of.get(user, {}).items() if t == args["text"]), None)
    if not mem_id:
        print(f"counterparts: remember refused for {belief_id}: {out.get('text', '')[:300]}", file=sys.stderr)
        return {"ok": False, "reason": data.get("reason")}
    belief_of.setdefault(user, {})[mem_id] = belief_id
    latest_of.setdefault(user, {})[belief_id] = mem_id
    text_of.setdefault(user, {})[mem_id] = args["text"]
    return {"ok": True, "memory_id": mem_id}


app = FastAPI()


class AddRequest(BaseModel):
    text: str
    user_id: str
    metadata: dict[str, Any] = {}


class UpdateRequest(BaseModel):
    beliefId: str
    text: str
    user_id: str
    metadata: dict[str, Any] = {}


class SearchRequest(BaseModel):
    query: str
    user_id: str
    limit: int = 20
    scope: str | list[str] | None = None  # accepted, not used: see the module docstring


def _add(req: AddRequest):
    belief_id = req.metadata.get("beliefId")
    if not belief_id:
        raise HTTPException(status_code=400, detail="metadata.beliefId is required")
    with lock:
        return _remember(req.user_id, str(belief_id), {"text": req.text})


def _update(req: UpdateRequest):
    with lock:
        prior = latest_of.get(req.user_id, {}).get(req.beliefId)
        args: dict[str, Any] = {"text": req.text}
        if prior:
            args.update(updates=prior, how="changed")
        return _remember(req.user_id, req.beliefId, args)


def _search(req: SearchRequest):
    global searches
    if not req.query.strip() or req.limit <= 0:
        return {"results": []}
    with lock:
        if req.user_id not in belief_of:
            # nothing was ever written for this user: no store to open, nothing to show
            return {"results": []}
        searches += 1
        # a fresh session per search: the harness names no session, and a session is not shown
        # the same memory twice (the hook's per-session dedup)
        out = _bridge().send({"op": "prompt", "user": req.user_id, "session": f"pmb-search-{searches:06d}",
                              "folder": FOLDER, "prompt": req.query})
        mapping = belief_of.get(req.user_id, {})
        texts = text_of.get(req.user_id, {})
    # the loud tier first, then the quiet one, each in the hook's own order
    tiers = [("loud", out.get("surfaced") or []), ("quiet", out.get("footnotes") or [])]
    results, seen, rank = [], set(), 0
    for tier, ids in tiers:
        for mem_id in ids:
            rank += 1
            belief_id = mapping.get(mem_id)
            if belief_id is None:
                # a memory this wrapper did not write: logged, so a reader can see whether any appear
                print(f"counterparts: the hook showed {mem_id}, not written through /add; left out", file=sys.stderr)
                continue
            if belief_id in seen:
                # a second memory of a belief already listed (an earlier version): listed once, at its best rank
                continue
            seen.add(belief_id)
            results.append({"id": belief_id, "memory": texts.get(mem_id, ""), "rank": rank,
                            "metadata": {"beliefId": belief_id, "memoryId": mem_id, "tier": tier}})
    return {"results": results[: req.limit]}


def _reset():
    global bridge, searches
    with lock:
        if bridge is not None:
            bridge.close()
            bridge = None
        for child in Path(DATA_ROOT).iterdir() if Path(DATA_ROOT).exists() else []:
            shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink(missing_ok=True)
        belief_of.clear()
        latest_of.clear()
        text_of.clear()
        searches = 0
    return {"ok": True}


# THE ORDER REQUESTS ARE SERVED IN. One request at a time, in the order they reach the service:
# asyncio.Lock hands itself to waiters first come, first served, while a plain threading lock lets
# whichever worker thread the scheduler wakes first win. The harness sends some requests without
# waiting for the one before (a session turn's `/update` is not awaited before the next turn's
# `/search`), so arrival order is the only order there is to keep.
turn = asyncio.Lock()


async def _in_order(fn, *args):
    async with turn:
        return await run_in_threadpool(fn, *args)


@app.post("/add")
async def add(req: AddRequest):
    return await _in_order(_add, req)


@app.put("/update")
async def update(req: UpdateRequest):
    return await _in_order(_update, req)


@app.post("/search")
async def search(req: SearchRequest):
    return await _in_order(_search, req)


@app.delete("/reset")
async def reset():
    return await _in_order(_reset)


@app.get("/health")
def health():
    return {"ok": True, "version": VERSION}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
