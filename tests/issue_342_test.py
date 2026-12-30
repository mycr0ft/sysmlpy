"""Issue #342: a subsetting ``:>`` target must supply the attribute type.

``attribute readings : ScalarValues::Integer [*];`` declares the type in
the package, and ``attribute n [1] :> readings;`` inherits it through
the subsetting.  The collector only read a written ``: TypedBy`` (and
``:>>`` redefinitions), so ``n`` ended up with ``type_name=None``: the
operand handler took ``box.n`` for a structure and reported
``'box.n' is a structure, not a value`` instead of the missing-input
verdict an unbound typed attribute earns.  Spelling the type out, or
giving a value, already worked.
"""

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

TEMPLATE = """
package P {
    attribute readings : ScalarValues::Integer [*];
    part box { attribute n [1] :TAIL:; }
    assert constraint positive { box.n > 0 }
}
"""

IMPLICIT = ":> readings"
EXPLICIT = ": ScalarValues::Integer :> readings"
VALUED = ":> readings = 5"


def _result(tail):
    model = sp.loads(TEMPLATE.replace(":TAIL:", tail))
    return check_constraints(model).results[0]


def test_subset_typed_attribute_is_an_unbound_input():
    result = _result(IMPLICIT)

    assert result.value is None
    assert result.reason == "MISSING_INPUT"
    assert "'n'" in result.error
    assert "structure" not in result.error


def test_explicit_type_agrees_with_the_subsetted_one():
    implicit = _result(IMPLICIT)
    explicit = _result(EXPLICIT)

    assert (explicit.value, explicit.reason) == (implicit.value, implicit.reason)
    assert explicit.reason == "MISSING_INPUT"


def test_valued_attribute_still_evaluates():
    result = _result(VALUED)

    assert result.value is True
    assert result.reason is None
    assert result.error is None
