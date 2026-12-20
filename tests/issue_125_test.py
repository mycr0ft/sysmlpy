"""Regression tests for issue #125 — Model navigation accessors are empty
for every loaded model, and there is no ``verifications`` accessor.

``loads()`` always wraps the source in a ``Model`` whose only children are
``Package`` objects, so the inherited ``_children_of_type`` never matched
anything below the package level.  ``Model._children_of_type`` now also
searches the direct children of each package; ``verifications`` was added
alongside ``requirements``/``states``/``actions``.
"""
import pytest

import sysmlpy

SOURCE = ("package P { requirement def R1; state def S; action def A; "
          "part def P1; attribute def X; verification def C1; }")

EXPECTED = {
    "requirements": ["R1"],
    "states": ["S"],
    "actions": ["A"],
    "parts": ["P1"],
    "attributes": ["X"],
    "verifications": ["C1"],
}


def _model():
    return sysmlpy.loads(SOURCE)


def test_model_children_are_packages():
    model = _model()
    assert [(c.__class__.__name__, c.name) for c in model.children] == [
        ("Package", "P")]


@pytest.mark.parametrize("prop", sorted(EXPECTED))
def test_model_accessor_finds_package_members(prop):
    model = _model()
    assert hasattr(model, prop), f"issue #125: Model has no {prop} accessor"
    assert [getattr(x, "name", None) for x in getattr(model, prop)] == \
        EXPECTED[prop]


def test_package_accessor_stays_direct():
    package = _model().children[0]
    assert [x.name for x in package.requirements] == ["R1"]
    assert package.find_all(type="requirement")[0].name == "R1"


def test_bare_source_still_requires_a_package():
    with pytest.raises(ValueError):
        sysmlpy.loads("requirement def R;")
