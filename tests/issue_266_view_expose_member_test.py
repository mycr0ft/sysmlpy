"""Regressions for issue #266: ``expose`` members of a view body.

A view body may contain ``expose`` members (SysML 2.0 8.2.2.12.4
``viewExpose``, via ``expose : EXPOSE (membershipExpose | namespaceExpose)``)::

    view v1 : V1 {
        expose Sensor;      # membership form
        expose P::*;        # namespace form
        expose P::*::**;    # recursive namespace form
    }

The grammar member (``Expose`` -> ``MembershipExpose``/``NamespaceExpose``)
carries its payload directly and owns none of the
``*BodyItem``/``*Member``/``*Element`` wrappers that the body loader
unwraps, so the member never reached ``View.children`` — it was reachable
only through the raw grammar tree (``grammar.body.children``), even though
``dump()`` round-tripped it.

The fix makes the ``Expose`` member a first-class model child with typed
accessors (``names``, ``namespace``, ``recursive``), mirroring the ``render``
member of issue #81.  Negative controls: a view body without ``expose`` must
stay empty of ``Expose`` children, and the grammar round trip must keep
``filter``/``render`` siblings intact.
"""

import pytest

import sysmlpy

HEAD = """package Demo {
    part def Sensor;
    view def V1;
    view v1 : V1 { %s }
}"""


def _normalize(text):
    return " ".join(text.split())


CASES = {
    "membership alone": "expose Sensor;",
    "namespace alone": "expose Demo::*;",
    "both forms": "expose Sensor; expose Demo::*;",
    "recursive membership": "expose Sensor::**;",
    "recursive namespace": "expose Demo::*::**;",
    "all forms": "expose Sensor; expose Demo::*; expose Sensor::**; "
    "expose Demo::*::**;",
    "with peer": "part peerX; expose Sensor;",
    "with render sibling": "render gridX; expose Sensor;",
    "with filter sibling": "filter @f1; expose Sensor;",
    "control no expose": "part peerX;",
}


@pytest.mark.parametrize("label,body", sorted(CASES.items()))
def test_view_body_survives_round_trip(label, body):
    """The view body must dump back to the text that was loaded."""
    source = HEAD % body
    model = sysmlpy.loads(source)
    first = model.dump()
    second = sysmlpy.loads(first).dump()
    assert _normalize(first) == _normalize(second)


def test_expose_members_reach_the_model():
    """``expose`` members are model children, not just grammar items."""
    model = sysmlpy.loads(HEAD % "expose Sensor; expose Demo::*;")
    view = model.find("v1")[0]
    assert [type(child).__name__ for child in view.children] == ["Expose", "Expose"]
    membership, namespace = view.children
    assert membership.names == ["Sensor"]
    assert not membership.namespace and not membership.recursive
    assert namespace.names == ["Demo"]
    assert namespace.namespace and not namespace.recursive


def test_recursive_expose_flags_are_readable():
    """``::**`` sets the recursive flag in both forms."""
    model = sysmlpy.loads(HEAD % "expose Sensor::**; expose Demo::*::**;")
    view = model.find("v1")[0]
    membership, namespace = view.children
    assert membership.names == ["Sensor"] and membership.recursive
    assert namespace.names == ["Demo"] and namespace.namespace and namespace.recursive


def test_expose_member_dump_fidelity():
    """The ``expose`` keyword and its forms must survive the round trip."""
    dumped = _normalize(sysmlpy.loads(HEAD % "expose Sensor; expose Demo::*;").dump())
    assert "expose Sensor;" in dumped
    assert "expose Demo::*;" in dumped


def test_expose_with_render_and_filter_siblings():
    """A mixed body keeps its expose child beside the other members."""
    model = sysmlpy.loads(HEAD % "filter @f1; expose Sensor; render gridX;")
    view = model.find("v1")[0]
    names = [type(child).__name__ for child in view.children]
    assert "Expose" in names and "RenderMember" in names
    dumped = _normalize(model.dump())
    assert "expose Sensor;" in dumped
    assert "render gridX;" in dumped


def test_expose_inside_a_nested_render_view():
    """An expose inside a render member's nested view loads too."""
    body = "render gridX { view p1 : V1 { expose Sensor; } }"
    model = sysmlpy.loads(HEAD % body)
    panel = model.find("p1")[0]
    assert [type(child).__name__ for child in panel.children] == ["Expose"]
    assert panel.children[0].names == ["Sensor"]


def test_unknown_expose_reference_still_loads():
    """Negative control: a dangling expose name is loaded, not swallowed."""
    model = sysmlpy.loads(HEAD % "expose nosuchX;")
    view = model.find("v1")[0]
    assert [child.names for child in view.children] == [["nosuchX"]]


def test_view_without_expose_has_no_expose_children():
    """Negative control: no ``Expose`` children when the body has none."""
    model = sysmlpy.loads(HEAD % "part peerX;")
    view = model.find("v1")[0]
    assert [type(child).__name__ for child in view.children] == ["Part"]
