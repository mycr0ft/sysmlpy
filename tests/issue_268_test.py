"""Regression tests for issue #268: the render child is a raw grammar payload.

The issue #81 fix put the rendering payload into the model as a
``RenderMember`` wrapping a grammar ``ViewRenderingMember``.  Two defects
remained:

* ``RenderMember.dump()`` raised ``ValueError('Not expecting any other root
  node names.')`` because the inherited ``Usage.dump`` walked the grammar
  payload through ``classtree``, which only accepts package/namespace roots.
* there was no accessor for the rendering name, so ``render g;`` exposed
  nothing but the raw payload.

The fix gives ``RenderMember`` a working standalone ``dump()`` and
``rendering_name`` / ``rendering_path`` accessors for the reference form,
and teaches ``DefinitionBodyItem`` to rebuild ``ViewRenderingMember`` so the
whole-model round trip keeps the member.
"""

import sysmlpy as sp
from sysmlpy.usage import RenderMember


def _render_child(src, name="V3"):
    view = sp.loads(src).find(name)[0]
    assert view.children, "view has no children"
    child = view.children[0]
    assert isinstance(child, RenderMember)
    return child


def test_issue_268_standalone_child_dump():
    child = _render_child("package P { view def V3 { render g; } }")
    assert child.dump() == "render g;"


def test_issue_268_rendering_name_accessor():
    child = _render_child("package P { view def V3 { render g; } }")
    assert child.rendering_name == "g"


def test_issue_268_rendering_name_qualified_reference():
    child = _render_child(
        "package P { view def V3 { render A::B::g; } }"
    )
    assert child.rendering_name == "g"
    assert child.rendering_path == "A::B::g"


def test_issue_268_whole_model_round_trip():
    src = "package P { view def V3 { render g; } }"
    out = sp.loads(src).dump()
    assert "render g;" in out, out
    again = sp.loads(out)
    assert again.dump() == out, out


def test_issue_268_standalone_dump_matches_model_line():
    src = "package P { view def V3 { render g; } }"
    child = _render_child(src)
    model_line = [
        line.strip()
        for line in sp.loads(src).dump().splitlines()
        if "render" in line
    ]
    assert model_line == [child.dump()], model_line


def test_issue_268_render_with_filter_and_expose_round_trip():
    src = (
        "package P { attribute f1; view def V3 {"
        " expose P::*; filter @f1; render g; } }"
    )
    out = sp.loads(src).dump()
    for expected in ("expose P::*;", "filter @f1;", "render g;"):
        assert expected in out, out
    again = sp.loads(out)
    assert again.dump() == out, out
