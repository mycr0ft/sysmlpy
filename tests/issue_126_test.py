"""Regression tests for issue #126 — search/traversal API inconsistencies.

Sub-items that this file pins down:

1. ``find_one(type=...)`` raised ``TypeError``.  It is now a deprecated alias
   for ``sysml_type=`` that forwards to ``find``.
2. ``traverse(lambda n: None)`` raised ``TypeError: ... takes 1 positional
   argument but 2 were given`` deep inside the walk.  The arity is now
   checked once up front, with a message that names the calling convention.
3. ``Transition`` objects are reachable from ``state.transitions`` but were
   invisible to ``find``/``find_all``/``traverse``.  They are now
   ``Searchable`` and surface through ``State._search_extras()``.

Item 4 (``children`` being scalar-or-list) is not covered here; it is still
open.
"""
import warnings

import pytest

import sysmlpy

STATE_SOURCE = ("package P { state def M { state a; state b; "
                "transition t first a then b; } }")


def _model():
    return sysmlpy.loads("package P { requirement def R1; }")


def test_find_one_type_keyword_forwards_with_deprecation():
    model = _model()
    with pytest.warns(DeprecationWarning):
        node = model.find_one(type="requirement")
    assert getattr(node, "name", None) == "R1"


def test_find_one_sysml_type_still_silent():
    model = _model()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        node = model.find_one(sysml_type="requirement")
    assert getattr(node, "name", None) == "R1"


def test_find_all_type_keyword():
    assert [n.name for n in _model().find_all(type="requirement")] == ["R1"]


def test_traverse_one_argument_callback_rejected_up_front():
    model = _model()
    with pytest.raises(TypeError) as excinfo:
        model.traverse(lambda n: None)
    message = str(excinfo.value)
    assert "callback(element, depth)" in message, message


def test_traverse_two_argument_callback_still_works():
    seen = []
    _model().traverse(lambda node, depth: seen.append(node))
    assert seen, "traverse visited nothing"


def test_transition_is_searchable_and_found():
    model = sysmlpy.loads(STATE_SOURCE)
    machine = model.find_all(type="state")[0]
    assert machine.transitions, "state exposes no transitions"
    found = model.find_all(type="transition")
    assert found, "issue #126: find_all(type='transition') is empty"
    assert type(found[0]).__name__ == "Transition"
    assert found[0].target == "b"


def test_transition_reachable_from_state_find():
    model = sysmlpy.loads(STATE_SOURCE)
    machine = model.find_all(type="state")[0]
    assert machine.find("t", sysml_type="transition") is not None


def test_traverse_reaches_transitions():
    model = sysmlpy.loads(STATE_SOURCE)
    seen = []
    model.traverse(lambda node, depth: seen.append(type(node).__name__))
    assert "Transition" in seen, seen
