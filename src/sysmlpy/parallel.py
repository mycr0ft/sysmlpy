#!/usr/bin/env python3
"""Process-pool helpers for parsing many files at once.

For independent files this is the pragmatic parallel answer: parse work is
CPU-bound and almost entirely inside the ANTLR runtime, so threads on a
GIL build make it *slower* (8 threads on one 97 KB model: 16.8 s vs 1.98 s
serial).  Once the per-thread prediction tables in
:mod:`sysmlpy.recognizers` are in play, free-threaded 3.14t can beat this,
but processes stay simpler and cheaper: no shared model objects to reason
about, no per-thread table copies, and a forked child inherits the warmed
tables so it never loads them at all.

    from sysmlpy.parallel import parse_files, dump_hashes
    results = parse_files(paths, workers=8)      # -> [FileResult, ...]
    hashes = dump_hashes(paths, workers=8)       # -> {path: sha1(dump)}

Measured over the 58-file library on a 12-core/24-thread host: 6.5x at 8
workers, 7.7x at 12, 7.9x at 16, 7.5x at 24, flat memory (692 MB at every
worker count, fork/COW sharing).  See ``docs/concurrency.md`` for the full
table, the protocol and the thread comparison.

Use threads instead only when workers must share in-memory model objects
(e.g. a long-lived LSP holding one :class:`~sysmlpy.definition.Model`).
"""

from __future__ import annotations

import hashlib
import os
import threading
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence

__all__ = ["FileResult", "default_workers", "parse_files", "dump_hashes"]

_MAX_WORKERS = 12


class FileResult(NamedTuple):
    """Outcome of parsing one file (picklable, small)."""

    path: str
    ok: bool
    payload: Optional[str]
    error: Optional[str]

    @property
    def dump(self) -> Optional[str]:
        return self.payload


def default_workers() -> int:
    """Workers to use when the caller does not say: CPU count, capped at 12.

    Measured over the 58-file library on a 12-core/24-thread host: 8 workers
    6.5x, 12 workers 7.7x, 16 workers 7.9x, 24 workers 7.5x -- the plateau is
    the physical core count (16 is 2% ahead of 12, inside the run-to-run
    spread), and forked children share the DFA tables copy-on-write, so extra
    workers cost no memory (692 MB at every count).  12 is where throughput
    stops paying; 24 (SMT only) is a small regression.
    """
    return max(1, min(_MAX_WORKERS, os.cpu_count() or 1))


def _init_worker() -> None:
    """Install the warm DFA cache once per child, before the first task."""
    try:
        from sysmlpy import dfa_cache

        dfa_cache.load_dfa_cache()
    except Exception:
        pass


def _pool_context():
    """Start context for the pool: ``fork`` alone, ``spawn`` when threaded.

    Fork is worth a lot here: warm the cache in the parent first and every
    child inherits the populated class tables copy-on-write, so it never
    pays the ~2 s / 81 MB per-process load at all.  It is only safe when no
    other thread is running, so a threaded caller gets an explicit ``spawn``
    context instead.

    The threaded case must *not* fall back to the interpreter default.  On
    Python 3.14 that default is ``forkserver``, and starting the forkserver
    means forking the caller -- if another thread happens to hold the import
    lock at that moment, the forkserver deadlocks before it can accept a
    single connection and ``ProcessPoolExecutor.map`` waits on it forever
    (seen as a hung test suite, not an error).  ``spawn`` execs a fresh
    interpreter, so no lock state is inherited and the failure mode is gone.
    """
    import multiprocessing as mp

    if threading.active_count() != 1:
        if "spawn" in mp.get_all_start_methods():
            return mp.get_context("spawn")
        return None
    if "fork" not in mp.get_all_start_methods():
        return None
    return mp.get_context("fork")


def _warm_parent() -> None:
    """Populate the class DFA tables so forked children inherit them."""
    _init_worker()


def _parse_one(args):
    path, result, include_text = args
    try:
        import sysmlpy

        with open(path, "r", encoding="utf-8") as f:
            source = f.read()
        model = sysmlpy.loads(source)
        if result == "dump":
            payload = model.dump()
        elif result == "dict":
            from sysmlpy.antlr_parser import parse

            payload = repr(parse(source, include_text=include_text))
        elif result == "summary":
            payload = repr(
                {
                    "members": len(getattr(model, "children", []) or []),
                    "name": getattr(model, "name", None),
                }
            )
        else:
            raise ValueError(f"unknown result kind: {result!r}")
        return FileResult(path, True, payload, None)
    except Exception as exc:  # keep the pool alive; report per file
        return FileResult(path, False, None, f"{type(exc).__name__}: {exc}")


def parse_files(
    paths: Iterable[str],
    workers: Optional[int] = None,
    result: str = "dump",
    include_text: bool = False,
    chunksize: int = 1,
) -> List[FileResult]:
    """Parse every path in a process pool, preserving input order.

    ``result`` selects the payload: ``"dump"`` (round-trip SysML text),
    ``"dict"`` (the internal parse dict, as ``repr``) or ``"summary"``.
    Per-file failures are reported in :attr:`FileResult.error` rather than
    raised, so one bad model cannot abort a sweep.

    Called from a thread, the pool uses ``spawn`` (see :func:`_pool_context`),
    which re-imports the caller's ``__main__``: keep it importable, guard the
    entry point with ``if __name__ == "__main__":`` as any spawn pool requires.
    """
    paths = list(paths)
    if not paths:
        return []
    workers = workers or default_workers()
    tasks = [(p, result, include_text) for p in paths]
    if workers == 1 or len(paths) == 1:
        _init_worker()
        return [_parse_one(t) for t in tasks]
    from concurrent.futures import ProcessPoolExecutor

    ctx = _pool_context()
    if ctx is not None and ctx.get_start_method() == "fork":
        _warm_parent()  # children inherit the tables copy-on-write
        initializer = None
    else:
        # ``spawn``/default children start clean: load the cache there.
        initializer = _init_worker
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=ctx, initializer=initializer
    ) as pool:
        return list(pool.map(_parse_one, tasks, chunksize=chunksize))


def dump_hashes(
    paths: Sequence[str],
    workers: Optional[int] = None,
    algorithms: Sequence[str] = ("sha1",),
) -> Dict[str, Any]:
    """``{path: {algo: hexdigest}}`` for ``loads()`` + ``dump()``.

    This is the shape a CI determinism gate wants: hash the serialized model
    serially and through the pool, and the two maps must be identical.  A
    file that fails to parse maps to ``{"error": "..."}`` instead.
    """
    results = parse_files(paths, workers=workers, result="dump")
    out: Dict[str, Any] = {}
    for res in results:
        if not res.ok or res.payload is None:
            out[res.path] = {"error": res.error or "no payload"}
            continue
        blob = res.payload.encode("utf-8")
        out[res.path] = {a: hashlib.new(a, blob).hexdigest() for a in algorithms}
    return out
