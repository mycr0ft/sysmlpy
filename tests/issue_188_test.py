"""#188: view usages inside action/state/verification/calculation definitions
must be visible through ``children`` and ``Model.find()``.
"""

import sysmlpy


def test_view_usage_inside_definitions():
    for kind in ("part", "action", "state", "verification", "calc"):
        source = "package P { %s def A { view v; } }" % kind
        model = sysmlpy.loads(source)
        a = model.find_one("A")
        assert a is not None
        assert [c.name for c in a.children] == ["v"], kind
        assert len(model.find("v")) == 1, kind
        assert len(model.find(sysml_type="view")) == 1, kind


def test_view_usage_inside_calc_usage():
    model = sysmlpy.loads("package P { part def A { calc c { view v; } } }")
    a = model.find_one("A")
    assert [c.name for c in a.children] == ["c"]
    c = model.find_one("c")
    assert [ch.name for ch in c.children] == ["v"]
    assert len(model.find("v")) == 1
    assert len(model.find(sysml_type="view")) == 1
