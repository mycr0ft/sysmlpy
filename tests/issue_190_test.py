"""#190: attributes declared inside state and calculation bodies must be
visible through ``children`` and ``Model.find()``.
"""

import sysmlpy


def test_attribute_inside_definitions():
    for kind in ("part", "state", "calc"):
        source = "package P { %s def A { attribute x; } }" % kind
        model = sysmlpy.loads(source)
        a = model.find_one("A")
        assert a is not None
        assert [c.name for c in a.children] == ["x"], kind
        assert len(model.find("x")) == 1, kind
        assert len(model.find(sysml_type="attribute")) == 1, kind


def test_attribute_inside_nested_state_usage():
    model = sysmlpy.loads("package P { state def A { state s1 { attribute x; } } }")
    a = model.find_one("A")
    assert [c.name for c in a.children] == ["s1"]
    assert len(model.find("x")) == 1
    assert len(model.find(sysml_type="attribute")) == 1


def test_attribute_inside_exhibit_state():
    model = sysmlpy.loads(
        "package P { part def A { exhibit state es { attribute x; } } }"
    )
    a = model.find_one("A")
    assert [c.name for c in a.children] == ["es"]
    assert len(model.find("x")) == 1
    assert len(model.find(sysml_type="attribute")) == 1


def test_attribute_inside_calc_usage():
    for source in (
        "package P { calc c { attribute x; } }",
        "package P { part def A { calc c { attribute x; } } }",
        "package P { action def A { calc c { attribute x; } } }",
    ):
        model = sysmlpy.loads(source)
        assert len(model.find("x")) == 1, source
        assert len(model.find(sysml_type="attribute")) == 1, source
