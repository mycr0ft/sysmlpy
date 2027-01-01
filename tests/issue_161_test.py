"""Regression test for issue #161: ``check_constraints()`` glued a
postfix type test (``n istype ScalarValues::Integer``) into one
unknown-name diagnostic instead of evaluating the classification
operator.  The evaluator now splits ``istype``/``hastype``/``@`` from
the operand and compares the operand's declared type against its
specialization closure (issue #288: a declared supertype conforms, so
``Integer`` is a ``Real`` while ``Real`` is not an ``Integer``).
"""

import sysmlpy as sp

_MODEL = """
package P {
    attribute n : ScalarValues::Integer = 1;
    attribute m : ScalarValues::Real = 2.5;
    %s
}
"""


def _results(body):
    model = sp.loads(_MODEL % body)
    return {
        r.expression_text: (r.value, r.error)
        for r in sp.check_constraints(model).results
    }


def test_issue_161_named_operand_istype_true():
    r = _results("assert constraint { n istype ScalarValues::Integer }")
    assert r["n istype ScalarValues::Integer"] == (True, None)


def test_issue_161_literal_operand_istype_true():
    r = _results("assert constraint { 1 istype ScalarValues::Integer }")
    assert r["1 istype ScalarValues::Integer"] == (True, None)


def test_issue_161_type_mismatch_is_false_not_error():
    r = _results("""
        assert constraint { n istype ScalarValues::Real }
        assert constraint { m istype ScalarValues::Integer }
    """)
    # Issue #288: Integer specializes Real, so the widening test conforms;
    # the narrowing test stays a definite False (not an error) because no
    # supertype of Real is Integer.
    assert r["n istype ScalarValues::Real"] == (True, None)
    assert r["m istype ScalarValues::Integer"] == (False, None)


def test_issue_161_hastype_and_at_operator():
    r = _results("""
        assert constraint { n hastype ScalarValues::Integer }
        assert constraint { m @ ScalarValues::Real }
    """)
    assert r["n hastype ScalarValues::Integer"] == (True, None)
    assert r["m @ ScalarValues::Real"] == (True, None)


def test_issue_161_untyped_operand_reports_unsupported_not_unknown_name():
    r = _results("assert constraint { missing istype ScalarValues::Integer }")
    value, error = r["missing istype ScalarValues::Integer"]
    assert value is None
    assert error is not None
    assert "istype" in error or "type" in error.lower()
    assert "Unknown name" not in error
