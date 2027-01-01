"""Concurrency regression tests: threads must not change parse results.

The failure these guard against was silent: parsing from a thread pool
produced *different-but-plausible* output for identical input, so a CI gate
comparing dumps would have gone flaky rather than red.

Three distinct causes, each covered here:

1. ``antlr_visitor._PARSE_SOURCE`` was a module-level cell holding the source
   text the visitor slices for text-preserving fallbacks.  One thread's
   ``finally`` blanked it while another thread was still visiting, so the
   same parse tree produced different dicts (and ``dump()`` output).
2. The generated recognizers keep ``decisionsToDFA`` / ``sharedContextCache``
   on the *class*; adaptive prediction mutates those tables in place, so two
   parsers predicting on them raced.  :mod:`sysmlpy.recognizers` gives each
   thread private tables with a shared read-only ATN.
3. ``dfa_cache.load_dfa_cache`` published ``load_attempted`` before the
   ~17k DFA states finished installing, so a second thread could start
   parsing half-installed tables on cold start.
"""

import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import sysmlpy
from sysmlpy import dfa_cache, recognizers

LIB = Path(__file__).resolve().parents[1] / "src" / "sysmlpy" / "library"

WITNESS = LIB / "domain" / "Quantities and Units" / "ISQAtomicNuclear.sysml"
SECOND = LIB / "domain" / "Quantities and Units" / "ISQBase.sysml"

needs_library = pytest.mark.skipif(
    not WITNESS.is_file() or not SECOND.is_file(),
    reason="shipped library models not found",
)


def _sig(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


@needs_library
def test_threaded_dump_matches_serial():
    """8 threads x 3 rounds over one model: exactly one signature."""
    source = WITNESS.read_text(encoding="utf-8")
    expected = _sig(sysmlpy.loads(source).dump())
    seen = []
    lock = threading.Lock()

    def task(_):
        try:
            value = _sig(sysmlpy.loads(source).dump())
        except Exception as exc:  # noqa: BLE001 - report, don't hide
            value = f"EXC {type(exc).__name__}: {exc}"
        with lock:
            seen.append(value)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(task, range(16)))

    assert set(seen) == {expected}, (
        f"{len(set(seen))} distinct results under threads: "
        f"{sorted(set(seen))[:4]} (serial {expected})"
    )


@needs_library
def test_threaded_visitor_dict_matches_serial():
    """The layer below ``loads()``: the visitor dict, not just the dump."""
    from sysmlpy.antlr_visitor import parse_to_dict

    source = WITNESS.read_text(encoding="utf-8")
    expected = _sig(repr(parse_to_dict(source)))
    seen = []
    lock = threading.Lock()

    def task(_):
        value = _sig(repr(parse_to_dict(source)))
        with lock:
            seen.append(value)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(task, range(8)))

    assert set(seen) == {expected}, sorted(set(seen))


@needs_library
def test_parse_source_is_thread_local():
    """``_verbatim_text`` must slice *this* thread's source, not a global."""
    from sysmlpy import antlr_visitor

    barrier = threading.Barrier(2, timeout=30)
    results = {}

    def worker(name, text):
        antlr_visitor._set_parse_source(text)
        barrier.wait()  # both threads have their source installed
        results[name] = antlr_visitor._get_parse_source()
        barrier.wait()  # neither has cleared it yet

    threads = [
        threading.Thread(target=worker, args=("a", "AAA")),
        threading.Thread(target=worker, args=("b", "BBB")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert results == {"a": "AAA", "b": "BBB"}


def test_parse_source_restores_previous_value():
    """``parse_to_dict`` restores the outer source rather than clearing it."""
    from sysmlpy import antlr_visitor

    try:
        antlr_visitor._set_parse_source("outer")
        with pytest.raises(Exception):
            antlr_visitor.parse_to_dict(123456)  # not str / file-like
        assert antlr_visitor._get_parse_source() == "outer"
    finally:
        antlr_visitor._set_parse_source("")


def _run_on_threads(fn, n=4):
    """Run *fn()* on *n* real threads, all alive at the same instant.

    ``ThreadPoolExecutor`` is not sufficient for the isolation assertions
    below: ``_make_parser`` is nearly free on the cold path (it allocates
    empty DFA lists and nothing else), so when no DFA cache file exists --
    which is the case on a fresh CI runner -- a single pool worker can
    drain the whole queue and every task then reports the same
    thread-local state.  That is a false pass with a pool and a false
    failure without one; a barrier plus explicit threads is neither.
    """
    barrier = threading.Barrier(n, timeout=300)
    results = [None] * n
    errors = []

    def run(i):
        try:
            barrier.wait()
            results[i] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(i,), name=f"concurrency-{i}")
        for i in range(n)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=300)

    assert not errors, errors
    return results


@needs_library
def test_each_thread_gets_private_prediction_tables():
    """Threads other than the adopting one must not share DFA tables."""
    source = SECOND.read_text(encoding="utf-8")
    recognizers.reset()
    # Primary claims (and adopts) the class tables.
    sysmlpy.loads(source)

    def task():
        from sysmlpy.antlr_parser import _make_parser

        parser = _make_parser(source)[2]
        return (
            id(parser.decisionsToDFA),
            id(parser.sharedContextCache),
            id(parser.atn),
        )

    seen = _run_on_threads(task, 4)

    tables = {r[0] for r in seen}
    caches = {r[1] for r in seen}
    assert len(tables) == len(seen), f"DFA tables shared between threads: {seen}"
    assert len(caches) == len(seen), "context caches shared between threads"


@needs_library
def test_secondary_threads_do_not_touch_class_tables():
    """Prediction on a worker thread must leave the class tables alone."""
    source = SECOND.read_text(encoding="utf-8")
    recognizers.reset()
    sysmlpy.loads(source)  # this thread adopts them

    from sysmlpy.antlr.SysMLv2Parser import SysMLv2Parser
    from sysmlpy.antlr.SysMLv2Lexer import SysMLv2Lexer

    def counts():
        return (
            sum(len(d.states) for d in SysMLv2Parser.decisionsToDFA),
            sum(len(d.states) for d in SysMLv2Lexer.decisionsToDFA),
        )

    before = counts()
    assert before[0] > 0, "expected a warmed class DFA table to compare against"

    _run_on_threads(lambda: sysmlpy.loads(source), 4)

    assert counts() == before, "worker threads mutated the shared class DFAs"


def test_install_invalidates_thread_tables():
    """A cache install must force every thread to rebuild its tables."""
    recognizers.reset()
    gen_before = recognizers.stats()["targets"]["sysml"]["gen"]
    first = recognizers.thread_classes("sysml")[1]
    assert recognizers.thread_classes("sysml")[1] is first
    recognizers.invalidate("sysml")
    assert recognizers.current_tables("sysml") is None
    assert recognizers.stats()["targets"]["sysml"]["gen"] > gen_before


def test_load_flag_published_after_install(monkeypatch, tmp_path):
    """A second loader must wait out the install, not read a half-built table."""
    dfa_cache.reset_for_tests()
    # Self-contained cache file: a fresh CI home has no default cache, and
    # load_dfa_cache() returns before installing when the path is missing,
    # which made this test pass only on machines with a warm ~/.cache.
    cache = tmp_path / "sysml.pkl"
    cache.write_bytes(dfa_cache._dump_payload(dfa_cache._payload("sysml")))
    started = threading.Event()
    release = threading.Event()
    real_install = dfa_cache._install

    def slow_install(payload, target="sysml"):
        started.set()
        release.wait(timeout=120)
        return real_install(payload, target)

    monkeypatch.setattr(dfa_cache, "_install", slow_install)
    first = {}
    second = {}
    threads = []

    one = threading.Thread(
        target=lambda: first.update(r=dfa_cache.load_dfa_cache(path=str(cache)))
    )
    threads.append(one)
    one.start()
    try:
        assert started.wait(timeout=120), "cache install never started"
        # Read the flag without taking _lock: this is what a racing thread
        # sees while the tables are still landing.
        raw = dfa_cache._state["targets"]["sysml"]
        assert (
            raw["load_attempted"] is False
        ), "load_attempted was published before the tables were installed"
        assert raw["loaded"] is False

        two = threading.Thread(
            target=lambda: second.update(r=dfa_cache.load_dfa_cache(path=str(cache)))
        )
        threads.append(two)
        two.start()
        two.join(timeout=1.0)
        assert (
            two.is_alive()
        ), "a second loader returned while the tables were half-installed"
    finally:
        release.set()
        for t in threads:
            t.join(timeout=120)

    assert first == {"r": True}
    assert second == {"r": True}
    state = dfa_cache.stats("sysml")
    assert state["load_attempted"] is True and state["loaded"] is True


@needs_library
def test_process_pool_matches_serial(tmp_path):
    """The pool helper must return byte-identical dumps to a serial parse."""
    from sysmlpy.parallel import dump_hashes, parse_files

    paths = [str(WITNESS), str(SECOND)]
    pooled = parse_files(paths, workers=2, result="dump")
    assert [r.path for r in pooled] == paths
    assert all(r.ok for r in pooled), [r.error for r in pooled]

    serial = {
        p: hashlib.sha1(
            sysmlpy.loads(Path(p).read_text(encoding="utf-8")).dump().encode()
        ).hexdigest()
        for p in paths
    }
    pooled_hashes = {p: v["sha1"] for p, v in dump_hashes(paths, workers=2).items()}
    assert pooled_hashes == serial


@needs_library
def test_pool_context_is_spawn_when_threaded():
    """Forking a threaded parent is what hangs: pick ``spawn`` instead."""
    import multiprocessing as mp

    from sysmlpy import parallel

    if "spawn" not in mp.get_all_start_methods():
        pytest.skip("spawn start method unavailable on this platform")

    stop = threading.Event()
    bystander = threading.Thread(
        target=lambda: stop.wait(60), name="bystander", daemon=True
    )
    bystander.start()
    try:
        ctx = parallel._pool_context()
    finally:
        stop.set()
        bystander.join(timeout=10)

    assert ctx is not None
    assert ctx.get_start_method() == "spawn"


@needs_library
def test_parse_files_survives_a_live_thread():
    """A threaded caller must still get results, not a deadlocked pool.

    On Python 3.14 the interpreter default is ``forkserver``, which forks
    the *caller* to start its server; a thread holding the import lock at
    that moment leaves the pool waiting for workers that never arrive.
    """
    from sysmlpy.parallel import parse_files

    paths = [str(WITNESS), str(SECOND)]
    stop = threading.Event()
    bystander = threading.Thread(
        target=lambda: stop.wait(60), name="bystander", daemon=True
    )
    bystander.start()
    try:
        results = parse_files(paths, workers=2)
    finally:
        stop.set()
        bystander.join(timeout=10)

    assert [r.ok for r in results] == [True, True], [r.error for r in results]
    assert results[0].payload == sysmlpy.loads(WITNESS.read_text()).dump()


def test_parse_files_reports_errors(tmp_path):
    """One bad file must not abort a batch."""
    from sysmlpy.parallel import parse_files

    bad = tmp_path / "broken.sysml"
    bad.write_text("this is not sysml {", encoding="utf-8")
    good = tmp_path / "good.sysml"
    good.write_text("package P { part def A; }", encoding="utf-8")

    results = parse_files([str(bad), str(good)], workers=1)
    assert [r.ok for r in results] == [False, True]
    assert results[0].error
    assert "package P" in (results[1].payload or "")
