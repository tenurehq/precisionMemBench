"""Thin PrecisionMemBench HTTP adapter for the unmodified MemoryBook API.

No benchmark fixtures, labels, expected answers, or scorer are imported here.
Run ``python ai_memory_book_service.py`` for the three-endpoint service.
FastAPI and Uvicorn are optional transport dependencies; the store needs neither.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from typing import Any

from memory_book import MemoryBook
from memory_book.named_recall import recall
from memory_book.store import MAX_SESSION_CHARS


UPSTREAM_COMMIT = "61a712a1754e7d27b6dee42da32a2c214b003ece"


def _text(value: Any, name: str, *, maximum: int = 4096,
          allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ValueError(f"{name} must be a nonempty string")
    if len(value) > maximum or "\x00" in value:
        raise ValueError(f"{name} exceeds its length limit or contains NUL")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{name} must be valid UTF-8") from exc
    # Opaque identifiers and scopes remain case- and whitespace-sensitive.
    return value


def _object(value: Any, required: set[str], allowed: set[str]) -> dict:
    if not isinstance(value, dict):
        raise ValueError("request must be a JSON object")
    if not required <= value.keys() or value.keys() - allowed:
        raise ValueError("request has missing or unexpected fields")
    return value


def _identity(kind: str, value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return kind + hashlib.sha256(raw.encode("utf-8")).hexdigest()


class PrecisionMemStore:
    """One fresh, private archive and ID map per service process.

    IDs are mapped to insertion-order session IDs, never indexed or used as a
    relevance signal. Each operation opens its own SQLite connection inside a
    process lock. The service must run with one worker: its map and private
    archive intentionally share a process lifetime and are discarded together.
    """

    def __init__(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="ai-memory-book-pmb-")
        self.path = Path(self._temporary.name) / "memory.sqlite3"
        self._lock = threading.RLock()
        self._closed = False
        self._next_session = 0
        self._belief_sessions: dict[tuple[str, str], str] = {}
        self._session_beliefs: dict[tuple[str, str], str] = {}
        self._labels: dict[tuple[str, str], tuple[str, ...]] = {}
        self._chapters: dict[tuple[str, str | None], str] = {}
        with MemoryBook(self.path):
            pass

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("PrecisionMemBench store is closed")

    def add(self, payload: Any) -> dict:
        request = _object(payload, {"text", "user_id", "metadata"},
                          {"text", "user_id", "metadata", "aliases"})
        text = _text(request["text"], "text", maximum=MAX_SESSION_CHARS)
        user = _text(request["user_id"], "user_id")
        metadata = request["metadata"]
        if not isinstance(metadata, dict):
            raise ValueError("metadata must be an object")
        belief = _text(metadata.get("beliefId"), "metadata.beliefId")
        scope = (_text(metadata["scope"], "metadata.scope")
                 if "scope" in metadata else None)
        if "aliases" in request:
            aliases = request["aliases"]
            if not isinstance(aliases, list):
                raise ValueError("aliases must be an array of strings")
            for alias in aliases:
                _text(alias, "alias", allow_empty=True)

        project = _identity("pmb_user_", user)
        with self._lock:
            self._check_open()
            key = (user, belief)
            session = self._belief_sessions.get(key)
            is_new = session is None
            if is_new:
                session = f"memory-{self._next_session:012d}"
            # The only searchable input is the supplied text. The official
            # runner already serializes canonical names/aliases into that text.
            # Aliases are supplied to the named lookup API separately. The provider
            # only uses labels corroborated by its visible source text.
            with MemoryBook(self.path) as book:
                receipt = book.ingest({
                    "project": project,
                    "project_name": "Memory archive",
                    "session_id": session,
                    "task_id": _identity("scope_", scope),
                    "task_title": "Memories",
                    "title": "Memory",
                    "messages": [{"role": "user", "content": text}],
                })
            self._labels[(project, session)] = tuple(request.get("aliases", ()))
            self._belief_sessions[key] = session
            self._session_beliefs[(project, session)] = belief
            self._chapters[(project, scope)] = receipt["chapter_id"]
            if is_new:
                self._next_session += 1
        return {"ok": True}

    def search(self, payload: Any) -> dict:
        request = _object(payload, {"query", "user_id"},
                          {"query", "user_id", "limit", "scope"})
        query = _text(request["query"], "query", maximum=8000, allow_empty=True)
        user = _text(request["user_id"], "user_id")
        limit = request.get("limit", 20)
        if type(limit) is not int or not 0 <= limit <= 50:
            raise ValueError("limit must be an integer between 0 and 50")
        scope = _text(request["scope"], "scope") if "scope" in request else None
        project = _identity("pmb_user_", user)
        with self._lock:
            self._check_open()
            chapter = self._chapters.get((project, scope)) if "scope" in request else None
            if limit == 0 or ("scope" in request and chapter is None):
                return {"results": []}
            with MemoryBook(self.path) as book:
                native = recall(
                    book, query, project=project,
                    task_id=_identity("scope_", scope) if "scope" in request else None,
                    labels=self._labels, limit=limit,
                )
            results = []
            seen = set()
            for hit in native["results"]:
                refs = hit["source_refs"]
                sessions = {ref["session_id"] for ref in refs}
                if not refs or len(sessions) != 1 or any(ref["project"] != project for ref in refs):
                    raise RuntimeError("native result has inconsistent source identity")
                source = (project, next(iter(sessions)))
                if source not in self._session_beliefs:
                    raise RuntimeError("native result has no external ID mapping")
                belief = self._session_beliefs[source]
                # A belief may span multiple native pages. Keep its first
                # native hit; do not re-rank, re-score, backfill, or expand it.
                if belief in seen:
                    continue
                seen.add(belief)
                results.append({"id": belief, "memory": hit["text"], "score": hit["score"]})
            return {"results": results}

    def reset(self) -> dict:
        with self._lock:
            self._check_open()
            with MemoryBook(self.path) as book:
                for project in book.projects():
                    book.delete_project(project["id"])
            self._belief_sessions.clear()
            self._session_beliefs.clear()
            self._chapters.clear()
            self._labels.clear()
            self._next_session = 0
        return {"ok": True}

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._temporary.cleanup()


def create_app():
    """Uvicorn application factory; no model, network client, or fixture access."""
    import asyncio
    from fastapi import FastAPI, HTTPException

    store = PrecisionMemStore()

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            store.close()

    app = FastAPI(title="AI-Memory-Book PrecisionMemBench adapter", lifespan=lifespan)
    app.state.memory = store
    # Queue all operations before dispatch to the worker pool, so worker
    # scheduling cannot reorder calls that already entered the same queue.
    queue = asyncio.Lock()

    async def dispatch(method, *args):
        async with queue:
            return await asyncio.to_thread(method, *args)

    @app.post("/add")
    async def add(payload: dict[str, Any]):
        try:
            return await dispatch(store.add, payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/search")
    async def search(payload: dict[str, Any]):
        try:
            return await dispatch(store.search, payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/reset")
    async def reset():
        return await dispatch(store.reset)

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=8080, workers=1)


if __name__ == "__main__":
    main()
