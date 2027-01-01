#!/usr/bin/env python3
"""Per-thread ANTLR recognizers with private prediction tables.

Why this module exists
----------------------
The generated recognizers keep their prediction state on the *class*::

    class SysMLv2Parser(Parser):
    atn = ATNDeserializer().deserialize(...)
    decisionsToDFA = [DFA(ds, i) for i, ds in enumerate(atn.decisionToState)]
    sharedContextCache = PredictionContextCache()

``atn`` is read-only once deserialized, so sharing it across threads is
safe.  ``decisionsToDFA`` and ``sharedContextCache`` are not: adaptive
prediction *mutates* them in place (``DFA.state[n]`` assignment,
``DFAState.setTransition``, ``configs`` growth).  Two parsers predicting
on one table is a formal data race, and the damage is not limited to a
crash -- in CPython with the GIL it silently returns different parse
trees for the same input (see ``tests/thread_parse_test.py``).

The fix mirrors what the Java runtime does per parser instance: every
thread gets its own ``decisionsToDFA`` + ``sharedContextCache`` while
sharing the (immutable) ``atn``.  The pair is memoized in
``threading.local()`` inside :func:`thread_classes`, which is what
``_make_parser`` in :mod:`sysmlpy.antlr_parser` and
:mod:`sysmlpy.kerml.kerml` call.

Cost model
----------
* The first thread to parse a grammar family *adopts* the class-level
  tables (zero copy, and exactly the historical single-threaded
  profile).  The class attributes then double as that thread's working
  set, so ``dfa_cache`` keeps persisting what it warms.
* Every other thread gets a private copy, unpickled from the warm DFA
  cache file when one is installed (the same ``_rebind_empty_contexts``
  pass the cache uses, ~2 s / ~80 MB for the SysML grammar) or rebuilt
  cold from the ATN when there is nothing to copy.
* ``SYSMLPY_THREAD_DFA_COLD=1`` forces the cold path for memory-tight
  consumers that would rather spend CPU than duplicate ~80 MB per
  thread.

Invalidation
------------
``dfa_cache._install`` bumps a generation counter (via
:func:`invalidate`); a thread holding a record from an older generation
rebuilds its tables on next use, so an install never leaves a parser
pinned to superseded tables.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, Optional, Tuple

__all__ = [
    "thread_classes",
    "current_tables",
    "current_payload",
    "invalidate",
    "reset",
    "stats",
]

_lock = threading.RLock()
_local = threading.local()

# target -> {"gen": int, "primary": Optional[int]}
_state: Dict[str, Dict[str, Any]] = {}
_stats = {
    "adoptions": 0,
    "copies": 0,
    "cold_builds": 0,
    "class_sets": 0,
}

_TARGETS = ("sysml", "kerml")
_COLD_ENV = "SYSMLPY_THREAD_DFA_COLD"


# ---------------------------------------------------------------------------
# internals
# ---------------------------------------------------------------------------


def _tstate(target: str) -> Dict[str, Any]:
    st = _state.get(target)
    if st is None:
        st = _state[target] = {"gen": 0, "primary": None}
    return st


def _force_cold() -> bool:
    value = os.environ.get(_COLD_ENV, "")
    return value.strip().lower() in ("1", "on", "true", "yes")


def _base_classes(target: str) -> Tuple[type, type]:
    """The generated (parser, lexer) classes that own the shared tables."""
    from sysmlpy.dfa_cache import _target_classes

    return _target_classes(target)


def _empty_tables(P: type, L: type) -> Tuple[Any, ...]:
    """Cold working set for both recognizers: the ATN + fresh empty tables.

    Returns the same 5-tuple shape as a cache payload (``P_atn, P_dfa,
    P_ctx, L_atn, L_dfa``) so a thread's tables are always bound to the
    ATN they were built against.
    """
    from antlr4.dfa.DFA import DFA
    from antlr4.PredictionContext import PredictionContextCache

    dfa_p = [DFA(ds, i) for i, ds in enumerate(P.atn.decisionToState)]
    dfa_l = [DFA(ds, i) for i, ds in enumerate(L.atn.decisionToState)]
    return (P.atn, dfa_p, PredictionContextCache(), L.atn, dfa_l)


def _private_tables(target: str, P: type, L: type) -> Tuple[tuple, str]:
    """A working set independent of the class attributes, plus its source."""
    if not _force_cold():
        try:
            from sysmlpy import dfa_cache

            payload = dfa_cache.private_tables(target)
        except Exception:
            payload = None
        if payload is not None:
            return payload, "cache"
    return _empty_tables(P, L), "cold"


def _subclass(base: type, atn: Any, dfa: list, ctx: Any, name: str) -> type:
    """Bind *atn*/*dfa*/*ctx* to a recognizer class.

    The ATN comes with the tables, never from ``base.atn``: an installed
    cache replaces the class ATN with its own deserialization, and an
    ``ATNConfig`` from one ATN never compares equal to one from another,
    so mixing them corrupts prediction outright.
    """
    return type(
        name,
        (base,),
        {
            "atn": atn,
            "decisionsToDFA": dfa,
            "sharedContextCache": ctx,
        },
    )


def _build(target: str) -> Dict[str, Any]:
    """Build this thread's working set for *target* (never the class tables)."""
    P0, L0 = _base_classes(target)
    claimed = False
    with _lock:
        st = _tstate(target)
        if st["primary"] is None:
            st["primary"] = threading.get_ident()
            claimed = True
        gen = st["gen"]

    if claimed and not _force_cold():
        # Adopt the installed tables: zero copy, and the single-threaded
        # profile is bit-for-bit what it was before this module existed.
        atn_p, dfa_p, ctx, atn_l, dfa_l = (
            P0.atn,
            P0.decisionsToDFA,
            P0.sharedContextCache,
            L0.atn,
            L0.decisionsToDFA,
        )
        P, L, source = P0, L0, "class"
    else:
        (atn_p, dfa_p, ctx, atn_l, dfa_l), source = _private_tables(target, P0, L0)
        suffix = "Thread" if source == "cache" else "ThreadCold"
        P = _subclass(P0, atn_p, dfa_p, ctx, P0.__name__ + "_" + suffix)
        L = _subclass(L0, atn_l, dfa_l, None, L0.__name__ + "_" + suffix)

    _stats[
        {"class": "adoptions", "cache": "copies", "cold": "cold_builds"}[source]
    ] += 1
    if P is not P0:
        _stats["class_sets"] += 1
    return {
        "gen": gen,
        "parser": P,
        "lexer": L,
        "dfa_p": dfa_p,
        "ctx": ctx,
        "dfa_l": dfa_l,
        "source": source,
    }


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------


def thread_classes(target: str = "sysml") -> Tuple[type, type]:
    """``(lexer_class, parser_class)`` bound to this thread's tables.

    Memoized per thread; the returned classes are safe to instantiate any
    number of times and never alias another thread's prediction tables.
    """
    records = getattr(_local, "records", None)
    if records is None:
        records = _local.records = {}
    entry = records.get(target)
    if entry is not None and entry["gen"] == _tstate(target)["gen"]:
        return entry["lexer"], entry["parser"]
    for _ in range(2):
        entry = _build(target)
        if entry["gen"] == _tstate(target)["gen"]:
            break
    records[target] = entry
    return entry["lexer"], entry["parser"]


def current_tables(target: str = "sysml") -> Optional[Dict[str, Any]]:
    """This thread's tables, or ``None`` when it has none yet (no build)."""
    records = getattr(_local, "records", None)
    if not records:
        return None
    entry = records.get(target)
    if entry is None or entry["gen"] != _tstate(target)["gen"]:
        return None
    return entry


def current_payload(target: str = "sysml") -> Optional[Tuple[Any, ...]]:
    """This thread's ``(parser_dfa, parser_ctx, lexer_dfa)`` triple, if any."""
    entry = current_tables(target)
    if entry is None:
        return None
    return entry["dfa_p"], entry["ctx"], entry["dfa_l"]


def invalidate(target: Optional[str] = None) -> None:
    """Discard every thread's tables for *target* (or all families)."""
    names = _TARGETS if target is None else (target,)
    with _lock:
        for name in names:
            st = _tstate(name)
            st["gen"] += 1
            st["primary"] = None
    records = getattr(_local, "records", None)
    if records is not None:
        for name in names:
            records.pop(name, None)


def reset() -> None:
    """Drop all state (generations, primary claims, counters)."""
    with _lock:
        for st in _state.values():
            st["gen"] += 1
            st["primary"] = None
        for key in _stats:
            _stats[key] = 0
    records = getattr(_local, "records", None)
    if records is not None:
        records.clear()


def stats() -> Dict[str, Any]:
    """Diagnostics: which source each thread's tables came from."""
    with _lock:
        return {
            "targets": {t: dict(_tstate(t)) for t in _TARGETS},
            "counters": dict(_stats),
            "cold_env": _force_cold(),
        }
