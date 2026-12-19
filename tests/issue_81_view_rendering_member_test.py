"""Regressions for issue #81: ``render`` members of a view body.

A view body may contain ``render`` members (SysML 2.0 8.2.2.12.4
``viewRenderingMember``).  The explicit form declares the rendering usage
inline::

    render rendering tableX : GridX :>> Views::View::viewRendering {
        view panelX : ColumnX { ... }
    }

and the reference form points at a rendering usage declared elsewhere::

    render gridX;

The explicit form was dropped whole at load time: the grammar member
(``ViewRenderingMember`` -> ``ViewRenderingUsage`` -> ``Usage`` ->
``UsageCompletion`` -> ``UsageBody`` -> ``DefinitionBody``) owns none of the
``*BodyItem``/``*Member``/``*Element`` wrappers that the body loader
unwraps, so the member, its declared name and its nested view usage never
reached the model and ``loads()`` -> ``dump()`` lost the whole block.

The negative controls are part of the fix: the reference form must keep
dumping with exactly one terminator (``render gridX;``, not ``render
gridX;;``), a rendering member outside a view body must keep loading, and a
nested view inside a plain ``part def`` body must be unaffected.
"""

import pytest

import sysmlpy

HEAD = """package Demo {
    rendering def GridX;
    view def ColumnX { attribute enabledX default true; }
    view def ReportX { %s }
}"""

TABLE = (
    "render rendering tableX : GridX :>> Views::View::viewRendering"
    " { view panelX : ColumnX { attribute :>> enabledX default false; } }"
)
GRID = "rendering gridX : GridX { view gridviewX : ColumnX; }"


def _normalize(text):
    return " ".join(text.split())


CASES = {
    "explicit bare": "render rendering tableX : GridX :>> "
                     "Views::View::viewRendering;",
    "explicit alone": TABLE,
    "explicit first": TABLE + " part peerX;",
    "explicit last": "part peerX; " + TABLE,
    "reference alone": "render gridX;",
    "reference mixed": GRID + " view def ReportX { render gridX; "
                       "part peerX; }",
    "part control": "part def HostX { part peerX; view panelX : ColumnX "
                    "{ attribute :>> enabledX default false; } }",
    "ordinary": "rendering gridX : GridX { view panelX : ColumnX "
                "{ attribute :>> enabledX default false; } }",
}


@pytest.mark.parametrize("label,body", sorted(CASES.items()))
def test_view_body_survives_round_trip(label, body):
    """The view body must dump back to the text that was loaded."""
    source = HEAD % body
    model = sysmlpy.loads(source)
    first = model.dump()
    second = sysmlpy.loads(first).dump()
    assert _normalize(first) == _normalize(second)


def test_explicit_rendering_member_reaches_the_model():
    """``render rendering tableX ...`` is a model child named ``tableX``."""
    model = sysmlpy.loads(HEAD % TABLE)
    report = model.find("ReportX")[0]
    names = [getattr(child, "name", None) for child in report.children]
    assert "tableX" in names


def test_explicit_rendering_member_keeps_nested_view():
    """The nested ``view panelX`` must load as reachable element."""
    model = sysmlpy.loads(HEAD % TABLE)
    panel = model.find("panelX")
    assert panel, "nested view inside a rendering member was lost"


def test_explicit_rendering_member_dumps_its_specialization():
    """The ``rendering`` keyword, type and redefinition must survive."""
    dumped = _normalize(sysmlpy.loads(HEAD % TABLE).dump())
    assert "render rendering tableX : GridX" in dumped
    assert ":>> Views::View::viewRendering" in dumped


def test_reference_rendering_member_has_one_terminator():
    """Negative control: ``render gridX;`` must not become ``gridX;;``."""
    dumped = _normalize(sysmlpy.loads(HEAD % "render gridX;").dump())
    assert "render gridX;" in dumped
    assert ";" * 2 not in dumped


def test_unknown_rendering_reference_still_loads():
    """Negative control: a dangling reference is loaded, not swallowed."""
    model = sysmlpy.loads(HEAD % "render nosuchX;")
    report = model.find("ReportX")[0]
    names = [getattr(child, "name", None) for child in report.children]
    assert "nosuchX" in names


def test_reference_rendering_member_keeps_nested_view():
    """The reference form may carry a body; its view must load too."""
    model = sysmlpy.loads(HEAD % "render gridX { view innerX : ColumnX; }")
    report = model.find("ReportX")[0]
    names = [getattr(child, "name", None) for child in report.children]
    assert "gridX" in names
    assert model.find("innerX")
