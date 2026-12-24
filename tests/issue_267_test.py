"""Regression tests for issue #267: ``filter`` never reaches the model.

A view definition body with ``filter @f1;`` parsed and round-tripped, but
the ``View`` element's ``children`` list was empty.  The body flatten path
in ``Usage.load_from_grammar`` dropped the ``ElementFilterMember`` payload
because it owns no model children (issue #81 / #266 sibling).

The fix surfaces the filter as a ``ViewFilter`` model child carrying the
filter expression text, without regressing the issue #163 preserve path
(which used to re-emit the grammar filter alongside rebuilt members).
"""

import sysmlpy as sp
from sysmlpy.usage import ViewFilter


def _view(src, name="V2"):
    return sp.loads(src).find(name)[0]


def test_issue_267_filter_is_a_model_child():
    view = _view("package P { attribute f1; view def V2 { filter @f1; } }")
    assert len(view.children) == 1, view.children
    child = view.children[0]
    assert isinstance(child, ViewFilter)
    assert child.expression_name == "@f1"


def test_issue_267_filter_round_trip():
    src = "package P { attribute f1; view def V2 { filter @f1; } }"
    out = sp.loads(src).dump()
    assert "filter @f1;" in out, out
    again = sp.loads(out)
    assert again.dump() == out, out
    assert again.find("V2")[0].children[0].expression_name == "@f1"


def test_issue_267_filter_child_dump():
    view = _view("package P { attribute f1; view def V2 { filter @f1; } }")
    assert view.children[0].dump() == "filter @f1;"


def test_issue_267_filter_not_duplicated_by_preserve_path():
    """Issue #163 preserved the grammar filter; it must not double up."""
    src = "package P { attribute f1; view def V2 { filter @f1; } }"
    out = sp.loads(src).dump()
    assert out.count("filter @f1;") == 1, out


def test_issue_267_filter_in_a_view_usage_body():
    view = _view(
        "package P { attribute f1; view v1 { filter @f1; } }", name="v1"
    )
    assert len(view.children) == 1, view.children
    assert isinstance(view.children[0], ViewFilter)
    assert view.children[0].expression_name == "@f1"


def test_issue_267_filter_parent_is_set():
    view = _view("package P { attribute f1; view def V2 { filter @f1; } }")
    assert view.children[0].parent is view
