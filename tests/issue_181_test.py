"""Issue #181: multiplicity moves before the typing on an explicitly typed redefinition."""

import sysmlpy


def _dump(body):
    src = (
        "package P { part def T; part def A { part x : T [0..*]; } part def B :> A { "
        + body
        + " } }"
    )
    return " ".join(sysmlpy.loads(src).dump().split())


def test_bound_after_type_stays_after_type():
    assert ":>> x : T [0];" in _dump(":>> x : T [0];")


def test_bound_before_type_stays_before_type():
    assert ":>> x [0] : T;" in _dump(":>> x [0] : T;")
