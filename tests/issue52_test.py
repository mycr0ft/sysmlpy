"""Issue #52: a ``view`` usage nested in a part or item body was dropped.

The nested-usage dispatch chain in ``antlr_visitor`` had arms for
rendering, interface and portion usages but none for ``viewUsage``, so a
``view`` inside a ``part``/``item`` body never reached the model: the dump
lost the text and ``find()`` could not see it.  Fixed in two layers, the
parser arm (so the text survives) and the usage loader (so the model gains
a ``View`` child), and both are asserted here across the arrangements the
reporter used.
"""

import pytest

from sysmlpy import loads
from sysmlpy.antlr_parser import parse


def count_views(node):
    """Number of ``ViewUsageContext`` nodes in a parse tree."""
    here = type(node).__name__ == "ViewUsageContext"
    return here + sum(count_views(c) for c in getattr(node, "children", None) or ())

PREFIX = """
package ExampleX {
    private import ScalarValues::Boolean;
    view def LayoutX {
        attribute enabledX : Boolean default true;
    }
"""

VIEW = "    view panelX : LayoutX { attribute :>> enabledX default false; }\n"

ARRANGEMENTS = {
    "top": PREFIX + VIEW + "}\n",
    "nested": PREFIX + "    part def HostX {\n" + VIEW + "    }\n}\n",
    "mixed": PREFIX + "    part def HostX {\n        part peerX;\n"
                      + VIEW + "    }\n}\n",
    "item": PREFIX + "    item def CrateX {\n" + VIEW + "    }\n}\n",
}


def round_trip(source):
    model = loads(source)
    return model, loads(model.dump())


@pytest.mark.parametrize("arrangement", sorted(ARRANGEMENTS))
def test_nested_view_survives_parse_and_dump(arrangement):
    source = ARRANGEMENTS[arrangement]

    assert count_views(parse(source)) == 1
    model, again = round_trip(source)
    assert len(model.find("panelX")) == 1
    assert count_views(parse(model.dump())) == 1
    assert again.dump() == model.dump()


@pytest.mark.parametrize("arrangement", sorted(ARRANGEMENTS))
def test_nested_view_is_a_model_child_with_its_body(arrangement):
    model = loads(ARRANGEMENTS[arrangement])
    panel = model.find("panelX")[0]

    assert type(panel).__name__ == "View"
    assert [type(child).__name__ for child in panel.children] == ["Attribute"]
    dump = model.dump()
    assert "view panelX : LayoutX" in dump
    assert ":>> enabledX default false" in dump
