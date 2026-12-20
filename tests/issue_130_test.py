"""Issue #130: requirement attributes vanished from the requirement element.

``requirement def R { attribute x; }`` loaded with an empty ``children``
list, so ``find("x")`` returned nothing, ``req_attributes`` was empty and
``dump()`` dropped the member.  The fix is on the loader side: the attribute
is populated into ``children`` *and* ``req_attributes``, and ``dump()``
prefers ``children`` so the member appears exactly once.
"""

import sysmlpy


def _norm(text: str) -> str:
    return " ".join(text.split())


def _only(src: str):
    model = sysmlpy.loads(src)
    issues = [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]
    return model, issues


def test_requirement_def_attribute_is_a_child():
    model, issues = _only("package P { requirement def R { attribute x; } }")
    req = model.find_one("R")
    assert req is not None
    assert [child.name for child in req.children] == ["x"]
    assert [entry[0] for entry in req.req_attributes] == ["x"]
    assert issues == []


def test_requirement_usage_attribute_survives_round_trip():
    src = "package P { requirement R { attribute y; } }"
    model, issues = _only(src)
    assert issues == []
    req = model.find_one("R")
    assert [child.name for child in req.children] == ["y"]
    dumped = req.dump()
    assert _norm(dumped) == _norm("requirement R { attribute y; }")
    # The member must appear once: the old dump emitted it from both
    # ``children`` and ``req_attributes``.
    assert _norm(dumped).count("attribute y;") == 1


def test_typed_requirement_attribute_keeps_its_type():
    model, issues = _only(
        "package P { private import ScalarValues::*; "
        "requirement def R { attribute x : Integer; } }"
    )
    assert issues == []
    req = model.find_one("R")
    child = req.children[0]
    assert child.name == "x"
    assert child.typed_by_name == "Integer"
    assert "attribute x : Integer;" in _norm(req.dump())
