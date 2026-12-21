"""Regression tests for issue #196.

``stable_ids()`` omitted state transitions: ``State`` stores transitions in
``State.transitions`` (reachable via ``find``/``traverse`` through
``_search_extras``) but the stable-ID walker visited only ``children``, so a
transition was absent from the map and ``t.stable_id`` returned ``None``.
"""
import sysmlpy as sp

SRC = ("package P { state def S { state a; state b; "
       "transition t first a then b; } }")


def test_transition_reachable_and_named():
    m = sp.loads(SRC)
    t = m.find_one("t")
    assert t is not None
    assert t in m.find(sysml_type="transition")


def test_named_transition_in_stable_ids_map():
    m = sp.loads(SRC)
    t = m.find_one("t")
    ids = sp.stable_ids(m)
    assert m.find_one("a") in ids
    assert t in ids
    assert ids[t]


def test_transition_stable_id_property_matches_map():
    m = sp.loads(SRC)
    t = m.find_one("t")
    ids = sp.stable_ids(m)
    assert t.stable_id
    assert t.stable_id == ids[t]


def test_transition_stable_id_stable_across_reparse():
    t1 = sp.loads(SRC).find_one("t")
    t2 = sp.loads(SRC).find_one("t")
    assert t1.stable_id == t2.stable_id


def test_unnamed_transition():
    src = ("package P { state def S { state a; state b; "
           "transition first a then b; } }")
    m = sp.loads(src)
    (t,) = m.find(sysml_type="transition")
    ids = sp.stable_ids(m)
    assert t in ids
    assert t.stable_id == ids[t]
    (t2,) = sp.loads(src).find(sysml_type="transition")
    assert t.stable_id == t2.stable_id


def test_transition_inside_exhibited_state():
    # nested state (transition held on a nested state's `transitions`)
    # and exhibit state usage (transition held on the exhibited state def)
    for src in (
        "package P { state def S { state on { state a; state b; "
        "transition t first a then b; } } }",
        "package P { state def S { state a; state b; "
        "transition t first a then b; } state def T { exhibit s : S; } }",
    ):
        m = sp.loads(src)
        t = m.find_one("t")
        assert t is not None, src
        ids = sp.stable_ids(m)
        assert t in ids
        assert t.stable_id == ids[t] != ""
        assert sp.loads(src).find_one("t").stable_id == ids[t]
