"""Issue #47: same-named definitions in separate packages.

Two packages each declaring ``part def A`` were both stored under the simple
key ``A`` (last write won) and ``_extract_supertypes`` kept only the last
segment of ``Base::A``, so ``Derived::A`` appeared to specialize itself and
the redefinition of the inherited part ``f`` could not be resolved.
"""

from sysmlpy import analyze, loads

SAME_NAME = """
package Base {
    part def A { part f; }
}
package Derived {
    part def A :> Base::A;
    part x : A { part y :>> f; }
}
"""

CONTROL = """
package Base {
    part def A { part f; }
}
package Derived {
    part def B :> Base::A;
    part x : B { part y :>> f; }
}
"""


def codes(source):
    return sorted(issue.code for issue in analyze(loads(source), style_checks=False))


def test_same_named_definition_is_not_a_cycle():
    assert codes(SAME_NAME) == []


def test_control_still_clean():
    assert codes(CONTROL) == []
