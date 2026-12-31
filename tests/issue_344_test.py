"""Issue #344: renaming a redefinition keeps the redefining attribute's type.

``attribute reading : ScalarValues::Integer :>> raw;`` redefines the
untyped ``raw`` and supplies the integer type.  Neither declaration
supplies a value, so the operand is an unbound Integer and the verdict
is MISSING_INPUT.  The redefinition alias sent the lookup to the base
``raw``, whose type is ``None``, so the operand was taken for a
structure and the check reported EVALUATION_ERROR.
"""

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

TEMPLATE = """
package P {
    part def Base { attribute raw; }
    part def Sample :> Base {
        attribute reading : ScalarValues::Integer :>> raw;
        assert constraint positive { reading > 0 }
    }
}
"""


def _result(template=None, replace=None):
    source = TEMPLATE if template is None else template
    if replace is not None:
        source = source.replace("reading", replace)
    result, = check_constraints(sp.loads(source)).results
    return result


def test_renamed_unbound_redefinition_is_a_missing_input():
    result = _result()

    assert result.value is None
    assert result.reason == "MISSING_INPUT"
    assert "structure" not in (result.error or "")


def test_same_name_spelling_agrees():
    result = _result(replace="raw")

    assert result.value is None
    assert result.reason == "MISSING_INPUT"


def test_both_spellings_agree():
    renamed = _result()
    same_name = _result(replace="raw")

    assert (renamed.value, renamed.reason) == (same_name.value, same_name.reason)


def test_typed_base_attribute_agrees():
    template = TEMPLATE.replace("attribute raw;",
                               "attribute raw : ScalarValues::Integer;")
    result = _result(template)

    assert result.value is None
    assert result.reason == "MISSING_INPUT"


def test_valued_redefinition_is_evaluated():
    template = TEMPLATE.replace(":>> raw;", ":>> raw = 1;")
    result = _result(template)

    assert result.value is True
    assert result.error is None


def test_valued_redefinition_can_fail():
    template = TEMPLATE.replace(":>> raw;", ":>> raw = 0;")
    result = _result(template)

    assert result.value is False
    assert result.error is None
