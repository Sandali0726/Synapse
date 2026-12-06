"""The one place that talks to Relate.

Relate is embedded: the whole graph lives in a single ``.rl`` file and runs
in-process. A store allows one writer at a time and a connection is bound to
the thread that opened it, so every query goes through a single dedicated
worker thread owned by :class:`Graph`.
"""

from __future__ import annotations

import atexit
import os
import queue
import threading
import weakref
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable

import relate

DEFAULT_STORE = Path(os.environ.get("SYNAPSE_DB", Path(__file__).resolve().parent.parent / "data" / "synapse.rl"))

SCHEMA = [
    "CREATE CONSTRAINT concept_id IF NOT EXISTS FOR (c:Concept) REQUIRE c.id IS UNIQUE",
    "CREATE CONSTRAINT student_id IF NOT EXISTS FOR (s:Student) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT question_id IF NOT EXISTS FOR (q:Question) REQUIRE q.id IS UNIQUE",
    "CREATE CONSTRAINT session_id IF NOT EXISTS FOR (s:Session) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT source_id IF NOT EXISTS FOR (s:Source) REQUIRE s.id IS UNIQUE",
    "CREATE CONSTRAINT course_id IF NOT EXISTS FOR (c:Course) REQUIRE c.id IS UNIQUE",
]


def _plain(value: Any) -> Any:
    """Convert Relate result values into JSON-friendly Python values."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return str(value)


class _Worker:
    """One daemon thread that owns the connection.

    A daemon thread (rather than ThreadPoolExecutor) is still alive while atexit
    handlers run, so a store that wasn't closed explicitly is still closed on the
    thread that opened it.
    """

    def __init__(self) -> None:
        self._q: queue.Queue = queue.Queue()
        self._t = threading.Thread(target=self._loop, name="relate", daemon=True)
        self._t.start()

    def _loop(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            fn, fut = item
            if fut.set_running_or_notify_cancel():
                try:
                    fut.set_result(fn())
                except BaseException as e:  # hand the error to the caller's thread
                    fut.set_exception(e)

    def call(self, fn: Callable[[], Any]) -> Any:
        if threading.current_thread() is self._t:
            return fn()
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut.result()

    def stop(self) -> None:
        self._q.put(None)
        self._t.join(timeout=5)


def _close_at_exit(ref: "weakref.ref[Graph]") -> None:
    g = ref()
    if g is not None:
        g.close()


class Graph:
    """A Relate store, accessed from one dedicated thread."""

    def __init__(self, path: str | os.PathLike = DEFAULT_STORE, read_only: bool = False):
        self.path = str(path)
        self.read_only = read_only
        self._lock = threading.Lock()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._worker = _Worker()
        try:
            self._conn = self._worker.call(lambda: relate.connect(self.path, read_only=read_only))
        except BaseException:
            self._worker.stop()
            raise
        atexit.register(_close_at_exit, weakref.ref(self))
        if not read_only:
            for stmt in SCHEMA:
                self.run(stmt)

    def run(self, query: str, params: dict | None = None) -> list[dict]:
        """Run one Cypher statement and return its rows as plain dicts."""

        def _do() -> list[dict]:
            cursor = self._conn.execute(query, params or {})
            return [_plain(dict(row)) for row in cursor.fetchall()]

        if self._conn is None:
            raise RuntimeError("the store is closed")
        return self._worker.call(_do)

    def one(self, query: str, params: dict | None = None) -> dict | None:
        rows = self.run(query, params)
        return rows[0] if rows else None

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                conn, self._conn = self._conn, None
                self._worker.call(conn.close)
                self._worker.stop()

    def __enter__(self) -> "Graph":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
