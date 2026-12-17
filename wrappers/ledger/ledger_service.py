"""PrecisionMemBench wrapper (github.com/tenurehq/precisionmembench): its /add, /search, /reset and /wait contract
over isolated Ledger services, one store per user_id (Ledger is one person's local memory).

    python benchmarks/precisionmembench/ledger_service.py

Environment: LEDGER_PMB_MODE (a key of benchmarks/locomo_local.JUDGES, default ledger-2b-int8), LEDGER_PMB_MODELS
(a directory holding bge-m3 and Qwen3-Reranker-0.6B), AML_BENCH_INSTINCT (the Instinct 2B base, for the 2B modes),
LEDGER_PMB_PYTHON (a Python with torch for the sidecar), LEDGER_PMB_ROOT (where the stores go), LEDGER_PMB_PORT
(default 8090) and LEDGER_PMB_HOST (default 127.0.0.1), LEDGER_PMB_WAIT_MS (recall.semantic_timeout_ms, default 3000;
at most 7000), LEDGER_PMB_SOURCE (person: the recall pushed before a turn, the default; explicit: a recall asked for).
Run from the repository root with PYTHONPATH=src;benchmarks.

/search returns what Ledger's own recall shows in full for the query, in its order: no threshold, ranking or limit
of the wrapper's own beyond the harness's `limit`. Pointer lines (ids without text) are not results. `scope` is not
a Ledger concept and is ignored, as the mem0 wrapper does."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agents_memory_ledger import client, sidecar
from agents_memory_ledger import config as settings
from locomo_local import judge
from run import _free_port

MODE = os.environ.get("LEDGER_PMB_MODE", "ledger-2b-int8")
SOURCE = os.environ.get("LEDGER_PMB_SOURCE", "person")
ROOT = Path(os.environ["LEDGER_PMB_ROOT"])


def title_of(text: str) -> str:
    """Ledger's title (40 characters at most): the start of the text, cut at a space."""
    text = " ".join(text.split())
    if len(text) <= 40:
        return text
    return text[:41].rsplit(" ", 1)[0] if " " in text[:41] else text[:40]


class Stores:
    """One Ledger data directory per user. One service runs at a time: each loads its own models on the GPU."""

    def __init__(self):
        self.lock = threading.Lock()
        self.ids: dict[str, dict[int, str]] = {}  # user -> Ledger fact id -> beliefId
        self.running: tuple[str, dict, subprocess.Popen] | None = None

    def _stop(self):
        if self.running:
            user, _, proc = self.running
            try:
                client.stop(ROOT / user, wait=30)
            finally:
                if proc.poll() is None:
                    proc.terminate()
            self.running = None

    def reset(self):
        with self.lock:
            self._stop()
            shutil.rmtree(ROOT, ignore_errors=True)
            ROOT.mkdir(parents=True)
            self.ids.clear()

    def _open(self, user: str) -> dict:
        if self.running and self.running[0] == user:
            return self.running[1]
        self._stop()
        data = ROOT / user
        data.mkdir(parents=True, exist_ok=True)
        setup, python = judge(MODE, Path(os.environ["LEDGER_PMB_MODELS"])), Path(os.environ["LEDGER_PMB_PYTHON"])
        updates = {"service.port": "auto",
                   "recall.semantic_timeout_ms": int(os.environ.get("LEDGER_PMB_WAIT_MS", "3000")),
                   "models.embedding.mode": "local", "models.embedding.url": f"http://127.0.0.1:{_free_port()}",
                   "models.embedding.model": str((Path(os.environ["LEDGER_PMB_MODELS"]) / "bge-m3").resolve()),
                   "models.embedding.command": [str(python), "-I", "-B", "-u", "{server}"],
                   "models.reranker.enabled": True, "models.reranker.model": str(setup["reranker_model"].resolve()),
                   "models.reranker.adapter": str(setup["reranker_adapter"].resolve()),
                   "models.reranker.profile": setup["reranker_profile"]}
        (data / "memory.toml").write_text(settings.changed(settings.load(data, {}), updates), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("AGENTS_MEMORY_LEDGER_")}
        proc = subprocess.Popen([sys.executable, "-m", "agents_memory_ledger", "service", "run", "--data-dir",
                                 str(data)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 240
        while not (service := client.find(data)):
            if proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"the Ledger service for {user} did not start")
            time.sleep(0.1)
        self.running = (user, service, proc)
        while True:  # the models load before the sidecar answers: Instinct 2B took up to ~104 s from cold
            state = client.call(service, "GET", "/v1/health", instance="pmb")[1]["semantic"]
            if state.get("state") in ("ready", "indexing") and state.get("judge_loaded"):
                break
            if state.get("state") == "failed" or time.monotonic() > deadline:
                raise RuntimeError(f"the sidecar for {user} did not load: {state}")
            time.sleep(0.5)
        self._indexed(data)
        return service

    @staticmethod
    def _indexed(data: Path):
        cfg = settings.load(data, {})
        url, store = sidecar.address(cfg), sidecar.store_id(cfg.file(cfg.values["storage"]["database"]))
        deadline = time.monotonic() + 120
        while sidecar.lacking(url, store, index=True, timeout=30.0) != 0:
            if time.monotonic() > deadline:
                raise RuntimeError("the sidecar did not index the store in time")
            time.sleep(0.3)

    def add(self, user: str, text: str, belief: str):
        with self.lock:
            service = self._open(user)
            status, out = client.call(service, "POST", "/v1/tools/call", {"tool": "fact_store", "args": {
                "action": "add", "title": title_of(text), "content": text, "origin": "said"}}, instance="pmb")
            result = out.get("result", {})
            if status != 200 or result.get("status") not in ("added", "exists"):
                raise RuntimeError(f"add failed for {belief}: {status} {out}")
            self.ids.setdefault(user, {})[int(result["fact_id"])] = belief

    def wait(self):
        with self.lock:
            if self.running:
                self._indexed(ROOT / self.running[0])

    def search(self, user: str, query: str, limit: int) -> list[dict]:
        with self.lock:
            if user not in self.ids:
                return []
            service = self._open(user)
            status, out = client.call(service, "POST", "/v1/recall", {
                "prompt": query, "session_id": uuid.uuid4().hex, "source": SOURCE}, instance="pmb", timeout=60)
            if status != 200 or out.get("degraded"):
                raise RuntimeError(f"recall failed or degraded: {status} degraded={out.get('degraded')}")
            beliefs = [self.ids[user][int(i)] for i in out["fact_ids"] if int(i) in self.ids[user]]
            return [{"id": b, "memory": "", "metadata": {"beliefId": b}} for b in beliefs[:limit]]


STORES = Stores()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict):
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

    def _do(self, work):
        try:
            self._send(200, work())
        except Exception as failed:  # noqa: BLE001 - the harness sees the failure instead of an empty answer
            # the harness reads a 500 as no results, which passes cases that expect none: every one is logged
            print(f"ERROR {self.command} {self.path}: {failed}", file=sys.stderr, flush=True)
            self._send(500, {"error": str(failed)})

    def do_DELETE(self):
        if self.path == "/reset":
            self._do(lambda: (STORES.reset(), {"ok": True})[1])

    def do_POST(self):
        req = self._body()
        if self.path == "/add":
            self._do(lambda: (STORES.add(req["user_id"], req["text"], req["metadata"]["beliefId"]), {"ok": True})[1])
        elif self.path == "/search":
            self._do(lambda: {"results": STORES.search(req["user_id"], req["query"], int(req.get("limit", 20)))})
        elif self.path == "/wait":
            self._do(lambda: (STORES.wait(), {"ok": True})[1])
        else:
            self._send(404, {"error": "not found"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    assert title_of("a " * 30) == ("a " * 20).strip() and title_of("short text") == "short text"
    assert len(title_of("x" * 99)) == 40
    port = int(os.environ.get("LEDGER_PMB_PORT", "8090"))
    ThreadingHTTPServer.allow_reuse_address = False  # on Windows reuse lets a stale wrapper share the port silently
    with ThreadingHTTPServer((os.environ.get("LEDGER_PMB_HOST", "127.0.0.1"), port), Handler) as server:
        print(f"ledger PrecisionMemBench wrapper ({MODE}, source={SOURCE}) on {port}", flush=True)
        try:
            server.serve_forever()
        finally:
            STORES._stop()
