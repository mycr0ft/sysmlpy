#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for the persistent ANTLR DFA cache (v0.84.0 — Goal 11 Batch 5).

Covers:
- save/load round-trip with byte-identical visitor output
- subprocess cold-start elimination (save in one process, load in the next)
- corrupt / wrong-shape / missing cache fallback (parse never breaks)
- disable flag (set_dfa_cache + SYSSMLPY_DFA_CACHE=off)
- stable cache keying
"""

import json
import os
import pickle
import subprocess
import sys
import threading

import pytest

from sysmlpy import dfa_cache
from sysmlpy.antlr.SysMLv2Lexer import SysMLv2Lexer
from sysmlpy.antlr.SysMLv2Parser import SysMLv2Parser

MODEL = """package P {
    part def Engine { attribute rpm : Real; }
    part def Vehicle { part engine : Engine; attribute speed : Real := 70; }
    part def Car :> Vehicle { port p; }
}"""


@pytest.fixture(autouse=True)
def _clean_cache_config():
    """Isolate tests from process-global cache overrides."""
    dfa_cache._state["enabled"] = None
    dfa_cache._state["directory"] = None
    dfa_cache.reset_for_tests()
    yield
    dfa_cache._state["enabled"] = None
    dfa_cache._state["directory"] = None
    dfa_cache.reset_for_tests()


P = SysMLv2Parser
L = SysMLv2Lexer


@pytest.fixture()
def pristine_snapshot():
    """Snapshot and restore the generated classes' ATN/DFA state."""
    snap = (P.atn, P.decisionsToDFA, P.sharedContextCache, L.atn, L.decisionsToDFA)
    yield snap
    P.atn, P.decisionsToDFA, P.sharedContextCache, L.atn, L.decisionsToDFA = snap
    dfa_cache.reset_for_tests()


def _visitor_dict(text):
    from sysmlpy import parse
    from sysmlpy.antlr_visitor import parse_to_dict

    parse(text)  # warm (and trigger save hooks)
    return parse_to_dict(text)


def _canon(d):
    return json.dumps(d, sort_keys=True, default=str)


class TestSaveLoadEquivalence:
    """Save a warm cache, reload it, and require identical output."""

    def test_round_trip_identical_visitor_dict(self, tmp_path, pristine_snapshot):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        dfa_cache.reset_for_tests()

        d1 = _visitor_dict(MODEL)
        assert dfa_cache.save_dfa_cache()
        assert dfa_cache.stats()["saved"] is True

        # hard-reset the generated classes to their pristine state so
        # the subsequent parse truly starts cold, then load the cache
        P.atn, P.decisionsToDFA, P.sharedContextCache, L.atn, L.decisionsToDFA = (
            pristine_snapshot
        )
        dfa_cache.reset_for_tests()
        assert dfa_cache.load_dfa_cache() is True

        d2 = _visitor_dict(MODEL)
        assert _canon(d1) == _canon(d2)

    def test_loaded_cache_used_for_fresh_parse(self, tmp_path, pristine_snapshot):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        _visitor_dict(MODEL)
        assert dfa_cache.save_dfa_cache()

        P.atn, P.decisionsToDFA, P.sharedContextCache, L.atn, L.decisionsToDFA = (
            pristine_snapshot
        )
        dfa_cache.reset_for_tests()
        assert dfa_cache.load_dfa_cache()
        assert dfa_cache.stats()["loaded"] is True

    def test_state_counts_match_after_restore(self, tmp_path, pristine_snapshot):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        _visitor_dict(MODEL)
        warm_counts = [len(d.states) for d in P.decisionsToDFA]
        assert dfa_cache.save_dfa_cache()

        P.atn, P.decisionsToDFA, P.sharedContextCache, L.atn, L.decisionsToDFA = (
            pristine_snapshot
        )
        dfa_cache.reset_for_tests()
        dfa_cache.load_dfa_cache()
        warm_counts2 = [len(d.states) for d in P.decisionsToDFA]
        assert sum(warm_counts) == sum(warm_counts2)


class TestFallbackSafety:
    """A broken cache must never break parsing."""

    def test_corrupted_cache_falls_back(self, tmp_path, pristine_snapshot):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        cache_file = dfa_cache.cache_file()
        os.makedirs(tmp_path, exist_ok=True)
        with open(cache_file, "wb") as f:
            f.write(b"this is not a pickle \x00\x01\x02")
        from sysmlpy import parse

        with pytest.warns(UserWarning, match="DFA cache load failed"):
            r = parse(MODEL)
        assert isinstance(r, tuple) and r[1] == []

    def test_wrong_payload_shape_falls_back(self, tmp_path, pristine_snapshot):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        cache_file = dfa_cache.cache_file()
        os.makedirs(tmp_path, exist_ok=True)
        with open(cache_file, "wb") as f:
            import pickle

            pickle.dump(("not", "a", "5-tuple"), f)
        from sysmlpy import parse

        with pytest.warns(UserWarning, match="unexpected cache payload"):
            r = parse(MODEL)
        assert isinstance(r, tuple) and r[1] == []

    def test_missing_file_is_silent(self, tmp_path, pristine_snapshot):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        assert dfa_cache.load_dfa_cache() is False  # no warning
        from sysmlpy import parse

        r = parse(MODEL)
        assert isinstance(r, tuple) and r[1] == []

    def test_cache_save_never_raises(self, tmp_path, pristine_snapshot, monkeypatch):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        # force the write to fail on an impossible directory
        # (cache_file/load_dfa_cache/save_dfa_cache take a `target`
        # keyword now — #35 added the KerML family)
        monkeypatch.setattr(
            dfa_cache,
            "cache_file",
            lambda *args, **kwargs: "/proc/impossible/dir/x.pkl",
        )
        with pytest.warns(UserWarning, match="DFA cache save failed"):
            assert dfa_cache.save_dfa_cache() is False
        from sysmlpy import parse

        r = parse(MODEL)
        assert isinstance(r, tuple) and r[1] == []


class TestConfiguration:

    def test_disabled_skips_save_and_load(self, tmp_path):
        dfa_cache.set_dfa_cache(enabled=False, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        from sysmlpy import parse

        r = parse(MODEL)
        assert isinstance(r, tuple) and r[1] == []
        assert dfa_cache.save_dfa_cache() is False
        assert dfa_cache.load_dfa_cache() is False
        assert not os.path.exists(dfa_cache.cache_file())

    def test_env_off_disables(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SYSSMLPY_DFA_CACHE", "off")
        dfa_cache.set_dfa_cache(enabled=None, directory=str(tmp_path))
        dfa_cache.reset_for_tests()
        assert dfa_cache.is_enabled() is False

    def test_env_path_overrides_directory(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SYSSMLPY_DFA_CACHE", str(tmp_path))
        dfa_cache.set_dfa_cache(enabled=None, directory=None)
        assert dfa_cache.stats()["directory"] == str(tmp_path)

    def test_default_directory_used_without_override(self, monkeypatch, tmp_path):
        monkeypatch.delenv("SYSSMLPY_DFA_CACHE", raising=False)
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
        dfa_cache.set_dfa_cache(enabled=None, directory=None)
        st = dfa_cache.stats()
        assert st["directory"].startswith(str(tmp_path))
        assert "sysmlpy" in st["directory"]

    def test_key_stable_and_file_derives_from_it(self, tmp_path):
        dfa_cache.set_dfa_cache(enabled=True, directory=str(tmp_path))
        k1 = dfa_cache.cache_key()
        k2 = dfa_cache.cache_key()
        assert k1 == k2
        assert len(k1) == 40  # sha1 hex
        assert dfa_cache.cache_file().endswith("dfa-%s.pkl" % k1[:16])


class TestSubprocessFlow:
    """End-to-end: save in one process, load in the next."""

    SCRIPT = """
import json, os, sys
sys.path.insert(0, {src!r})
os.environ["SYSSMLPY_DFA_CACHE"] = {cache_dir!r}
from sysmlpy import dfa_cache
dfa_cache.reset_for_tests()
from sysmlpy import parse
from sysmlpy.antlr_visitor import parse_to_dict
text = {model!r}
r = parse(text)
ok = isinstance(r, tuple) and r[1] == []
d = parse_to_dict(text)
saved = dfa_cache.stats()["saved"]
loaded = dfa_cache.stats()["loaded"]
print(json.dumps({{"ok": ok, "saved": saved, "loaded": loaded,
                   "dict": json.dumps(d, sort_keys=True, default=str)}}))
"""

    def _run(self, tmp_path, mode):
        env = dict(os.environ)
        script = self.SCRIPT.format(
            src=os.path.abspath("src"), cache_dir=str(tmp_path), model=MODEL
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=600,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr[-800:]
        line = proc.stdout.strip().splitlines()[-1]
        return json.loads(line)

    def test_save_then_load_across_processes(self, tmp_path):
        first = self._run(tmp_path, "save")
        assert first["ok"] is True
        assert first["saved"] is True
        assert first["loaded"] is False
        cache_dir = dfa_cache._cache_directory.__wrapped__ if False else None
        # the subprocess used tmp_path as its cache dir; the file exists
        files = os.listdir(tmp_path)
        assert any(f.startswith("dfa-") and f.endswith(".pkl") for f in files)

        second = self._run(tmp_path, "load")
        assert second["ok"] is True
        assert second["loaded"] is True
        assert second["saved"] is False  # cache file exists
        assert first["dict"] == second["dict"]  # identical parse output

    def test_loaded_run_faster_than_cold(self, tmp_path):
        # not a hard assertion (timing is flaky in CI); recorded for
        # the benchmark docs via a generous upper bound
        import time

        self._run(tmp_path, "save")
        t0 = time.perf_counter()
        second = self._run(tmp_path, "load")
        t1 = time.perf_counter()
        assert second["loaded"] is True
        # a loaded cache must never be slower than the measured cold
        # start of this grammar (~8.4 s for the big benchmark model;
        # this small model is well under a second warm)
        assert (t1 - t0) < 60


class TestPickleDepth:
    """A warm DFA graph nests thousands of frames deep, so ``pickle.dumps``
    at the default recursion limit raises ``RecursionError`` on 3.11 — the
    cache then silently never persisted.  ``_dump_payload`` must clear it."""

    def test_dump_payload_survives_a_deep_graph(self):
        # Depth is a constant, not a multiple of the ambient recursion limit:
        # other code raises that limit (evaluator.py to 5000), and a test that
        # scales with it silently deepens its own chain past the helper's
        # ladder.  25k nested lists cost ~60k frames, ~5x the real DFA graph.
        depth = 25_000
        limit = sys.getrecursionlimit()
        deep = []
        node = deep
        for _ in range(depth):
            nxt = []
            node.append(nxt)
            node = nxt
        blob = dfa_cache._dump_payload(deep)
        assert isinstance(pickle.loads(blob), list)
        assert sys.getrecursionlimit() == limit, "limit must be restored"
        assert threading.stack_size() == 0, "stack size must be restored"

    def test_exhausted_ladder_reraises_the_recursion_error(self, monkeypatch):
        # A bare ``raise`` after the ladder's loop has no active exception to
        # re-raise and surfaces RuntimeError, which hides the real cause.  When
        # every rung fails the caller must see RecursionError (save_dfa_cache
        # keys off it), never RuntimeError.
        payload = [[["x"]]]

        def always_too_deep(*args, **kwargs):
            raise RecursionError("simulated: ladder exhausted")

        monkeypatch.setattr(dfa_cache, "_dumps_on_big_stack", always_too_deep)
        monkeypatch.setattr(pickle, "dumps", always_too_deep)
        with pytest.raises(RecursionError):
            dfa_cache._dump_payload(payload)

    def test_real_payload_round_trips_through_dump_payload(self, tmp_path):
        """The guard has to work on the actual DFA payload, not just toy data."""
        limit = sys.getrecursionlimit()
        payload = dfa_cache._payload("sysml")
        blob = dfa_cache._dump_payload(payload)
        assert len(pickle.loads(blob)) == len(payload)
        assert sys.getrecursionlimit() == limit
        assert threading.stack_size() == 0

    def test_plain_pickle_of_the_real_payload_is_what_breaks(self):
        """Documents the failure the helper defends against (3.11 and older)."""
        payload = dfa_cache._payload("sysml")
        try:
            pickle.dumps(payload, protocol=dfa_cache._CACHE_PROTOCOL)
        except RecursionError:
            return  # exactly the bug: cache never persisted
        assert sys.version_info >= (3, 12), (
            "pickling the DFA graph only survives by accident on newer interpreters; "
            "if it stopped raising on 3.11 the fix is still required for older limits"
        )


class TestSupersede:
    """A strictly-warmer in-process cache replaces the cache file
    (v0.96.1): DFA states learned after the file was last written (new
    grammar paths — e.g. short-name `<...>` forms) must persist, or
    every fresh process pays the adaptive-prediction cost again."""

    def _run_model(self, tmp_path, model):
        import json as _json

        env = dict(os.environ)
        script = TestSubprocessFlow.SCRIPT.format(
            src=os.path.abspath("src"), cache_dir=str(tmp_path), model=model
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=600,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr[-800:]
        line = proc.stdout.strip().splitlines()[-1]
        return _json.loads(line)

    def test_warmer_cache_supersedes_existing_file(self, tmp_path):
        # 1st process: file born from the base MODEL.
        first = self._run_model(
            tmp_path, "package P { part def E { attribute rpm : Real; } }"
        )
        assert first["saved"] is True
        files = [f for f in os.listdir(str(tmp_path)) if f.startswith("dfa-")]
        file_a = os.path.join(str(tmp_path), files[0])
        size_a = os.path.getsize(file_a)

        # 2nd process: loads the file, then parses constructs with NEW
        # decision paths (short-name `<X>`) — strictly more DFA states.
        second = self._run_model(
            tmp_path, "package Q { attribute <sn> s : T; port p :> q; }"
        )
        assert second["loaded"] is True
        # The warm cache now exceeds the file's states: supersede.
        assert second["saved"] is True
        assert os.path.getsize(file_a) > size_a

    def test_equal_cache_does_not_rewrite(self, tmp_path):
        # Same model twice: no growth -> no rewrite (original behavior).
        model = "package P { part def E { attribute rpm : Real; } }"
        first = self._run_model(tmp_path, model)
        assert first["saved"] is True
        files = [f for f in os.listdir(str(tmp_path)) if f.startswith("dfa-")]
        file_a = os.path.join(str(tmp_path), files[0])
        size_a = os.path.getsize(file_a)
        second = self._run_model(tmp_path, model)
        assert second["saved"] is False
        assert os.path.getsize(file_a) == size_a
