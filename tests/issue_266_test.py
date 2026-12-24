"""Regression tests for issue #266: ``expose`` never reaches the model.

A view usage body with ``expose Sensor;`` / ``expose P::*;`` parsed and
round-tripped, and the parse tree carried both ``Expose`` members under
``grammar.body.children``, but the ``View`` element's ``children`` list was
empty: the ``Usage.load_from_grammar`` body flatten path dropped payload
members that own no model children (same failure mode as ``render``,
issue #81).

The fix surfaces each ``expose`` as a ``ViewExpose`` model child with typed
accessors (membership vs namespace form, qualified name path, recursive
flag).
"""

import sysmlpy as sp
from sysmlpy.usage import ViewExpose


def _view(src, name="v1"):
    return sp.loads(src).find(name)[0]


def test_issue_266_membership_expose_is_a_model_child():
    view = _view(
        "package P { part def Sensor; view v1 { expose Sensor; } }"
    )
    assert len(view.children) == 1, view.children
    child = view.children[0]
    assert isinstance(child, ViewExpose)
    assert child.is_membership is True
    assert child.is_namespace is False
    assert child.is_wildcard is False
    assert child.qualified_name == "Sensor"
    assert child.name == "Sensor"


def test_issue_266_namespace_expose_is_a_model_child():
    view = _view("package P { view v1 { expose P::*; } }")
    assert len(view.children) == 1, view.children
    child = view.children[0]
    assert isinstance(child, ViewExpose)
    assert child.is_namespace is True
    assert child.is_membership is False
    assert child.is_wildcard is True
    assert child.qualified_name == "P"


def test_issue_266_recursive_flag():
    view = _view("package P { view v1 { expose P::**; } }")
    child = view.children[0]
    assert child.is_recursive is True
    assert child.qualified_name == "P"


def test_issue_266_two_exposes_reach_the_model():
    """The probe case: children was empty, grammar body had both members."""
    view = _view(
        "package P { part def Sensor; view v1 {"
        " expose Sensor; expose P::*; } }"
    )
    assert len(view.children) == 2, view.children
    assert all(isinstance(c, ViewExpose) for c in view.children)
    assert [c.qualified_name for c in view.children] == ["Sensor", "P"]


def test_issue_266_grammar_body_agrees_with_children():
    """Each model child corresponds to a grammar Expose payload."""
    view = _view("package P { part def Sensor; view v1 { expose Sensor; } }")

    def collect_exposes(node, found):
        if type(node).__name__ == "Expose":
            found.append(node)
        for c in getattr(node, "children", []) or []:
            collect_exposes(c, found)
        return found

    grammar_members = collect_exposes(view.grammar.body, [])
    assert len(grammar_members) == len(view.children) == 1
    payload = grammar_members[0].children[0]
    assert type(payload).__name__ == "MembershipExpose"


def test_issue_266_expose_dump_and_round_trip():
    src = "package P { part def Sensor; view v1 { expose Sensor; expose P::*; } }"
    model = sp.loads(src)
    out = model.dump()
    assert "expose Sensor;" in out, out
    assert "expose P::*;" in out, out
    again = sp.loads(out)
    assert again.dump() == out, out
    view = again.find("v1")[0]
    assert [c.qualified_name for c in view.children] == ["Sensor", "P"]


def test_issue_266_expose_child_dump():
    view = _view("package P { view v1 { expose P::*; } }")
    assert view.children[0].dump() == "expose P::*;"


def test_issue_266_parent_is_set():
    view = _view("package P { view v1 { expose P::*; } }")
    assert view.children[0].parent is view
