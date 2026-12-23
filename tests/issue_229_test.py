"""Regression test for issue #229: analysis-body assignments never reach
the constraint evaluator.

Analysis-body assignments (``x = 2;``, ``out y : ScalarValues::Integer =
2;``) parse as ``DefaultReferenceUsage`` whose value lives directly on
the node; the collector only read the nested ``completion`` valuepart, so
the assignments got scope entries but their explicit values were never
collected::

    x  -> "'x' is a structure, not a value"
    y  -> "'y' is a structure, not a value"   (z, a plain attribute, works)

Default values from ``DefaultReferenceUsage`` now feed the collector for
non-return parameters too.
"""

import sysmlpy as sp

# The reporter's repro.
_REPRO = """
package P { analysis a {
    x = 2;
    out y : ScalarValues::Integer = 2;
    attribute z : ScalarValues::Integer = 2;
    assert constraint { %(expr)s } } }
"""


def _result(expression):
    results = sp.check_constraints(
        sp.loads(_REPRO % {"expr": expression})).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_229_assignment_value_reaches_evaluator():
    r = _result("x > 0")
    assert (r.value, r.error) == (True, None)


def test_issue_229_out_parameter_assignment_value_reaches_evaluator():
    r = _result("y > 0")
    assert (r.value, r.error) == (True, None)


def test_issue_229_plain_attribute_unchanged():
    """Control: an ``attribute`` declaration already worked before."""
    r = _result("z > 0")
    assert (r.value, r.error) == (True, None)
