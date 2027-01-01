"""Issue #312: ``subparts`` must count the value binding of a composite feature.

A composite feature's declared multiplicity is a lower bound, not a
count: ``part m : Module[0..*] = (lib1, lib2)`` composes two parts even
though its lower bound is zero.  The collection therefore takes the
bound occurrences when the feature has a value binding, and falls back
to the declared lower bound when it does not.
"""

import pytest

import sysmlpy as sp
from sysmlpy.evaluator import check_constraints

HEADER = """package P {
    private import SequenceFunctions::size;
    part def Module;
    part spare : Module;
    part lib1 : Module;
    part lib2 : Module;
    part lib3 : Module;
"""


def _model(rack_body, want):
    return sp.loads(HEADER + f"""    part def Rack {{ {rack_body} }}
    part rack : Rack;
    assert constraint {{ size(rack.subparts) == {want} }}
}}
""")


def _count(model):
    value = sp.evaluate_expression("P::rack.subparts", model=model)
    return len(value) if isinstance(value, list) else value


def test_issue_reproducer():
    """The report's model: a bound feature composes what it names."""
    model = sp.loads("""
package P {
    private import SequenceFunctions::size;
    part def Module;
    part def Rack {
        part m : Module[0..*] = (P::lib1, P::lib2);
    }
    part rack : Rack;
    part lib1 : Module;
    part lib2 : Module;
    attribute n = size(rack.subparts);
    assert constraint { n == 2 }
}
""")
    report = check_constraints(model)

    assert not report.failed and not report.errored, report.errored
    assert _count(model) == 2
    assert len(sp.evaluate_expression("P::rack.m", model=model)) == 2
    assert sp.evaluate_expression("P::n", model=model) == 2
    assert [
        occ.node.qname[-1]
        for occ in sp.evaluate_expression("P::rack.subparts", model=model)
    ] == ["lib1", "lib2"]


@pytest.mark.parametrize(
    "body, want",
    [
        # no binding: the declared lower bound still decides (#311)
        ("part m : Module;", 1),
        ("part m : Module[1..*];", 1),
        ("part m : Module[3];", 3),
        ("part m : Module[*];", 0),
        ("part m : Module[0..3];", 0),
        ("part m : Module[0..*];", 0),
        ("part m : Module[*] default null;", 0),
        ("part m : Module[0..*] = null;", 0),
        # binding: the bound occurrences decide
        ("part m : Module[0..1] = spare;", 1),
        ("part m : Module[0..*] = spare;", 1),
        ("part m : Module[0..*] = P::lib1;", 1),
        ("part m : Module[0..1] = P::spare;", 1),
        ("part m : Module[0..*] = (P::lib1, P::lib2);", 2),
        ("part m : Module[0..*] = (lib1, lib2, lib3);", 3),
        ("part m : Module = (lib1, lib2);", 2),
        ("part m : Module[3] = (lib1, lib2);", 2),
    ],
)
def test_subparts_counts(body, want):
    model = _model(body, want)

    report = check_constraints(model)

    assert not report.failed and not report.errored, report.errored
    assert _count(model) == want


def test_binding_in_supertype_is_counted():
    """A binding the definition inherits composes its parts too."""
    model = sp.loads(HEADER + """
    part def Base { part m : Module[0..*] = (lib1, lib2); }
    part def Rack :> Base;
    part rack : Rack;
    assert constraint { size(rack.subparts) == 2 }
}
""")

    report = check_constraints(model)

    assert not report.failed and not report.errored, report.errored
    assert _count(model) == 2


def test_binding_of_a_collection_is_counted():
    """A binding may name another composite's collection."""
    model = sp.loads(HEADER + """
    part def Tray { part t : Module[0..*] = (lib1, lib2); }
    part tray : Tray;
    part def Rack { part m : Module[0..*] = tray.t; }
    part rack : Rack;
    assert constraint { size(rack.subparts) == 2 }
}
""")

    report = check_constraints(model)

    assert not report.failed and not report.errored, report.errored
    assert _count(model) == 2


def test_part_named_by_a_binding_is_counted_once():
    """A part reached through a binding is still one part."""
    model = sp.loads(HEADER + """
    part def Rack {
        part m : Module[0..*] = (a, b);
        part a : Module;
        part b : Module;
    }
    part rack : Rack;
    assert constraint { size(rack.subparts) == 2 }
}
""")

    report = check_constraints(model)

    assert not report.failed and not report.errored, report.errored
    assert [
        occ.node.qname[-1]
        for occ in sp.evaluate_expression("P::rack.subparts", model=model)
    ] == ["a", "b"]


def test_local_binding_shadows_inherited_child():
    """A locally declared feature hides the inherited one, bound or not."""
    model = sp.loads(HEADER + """
    part def Base { part m : Module[0..*] = (lib1, lib2, lib3); }
    part def Rack :> Base { part m : Module[1]; }
    part rack : Rack;
    assert constraint { size(rack.subparts) == 1 }
}
""")

    report = check_constraints(model)

    assert not report.failed and not report.errored, report.errored
    assert _count(model) == 1
