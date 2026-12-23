"""Regression test for issue #228: a unit inside a glued comparison.

``_evaluate_glued`` split glued text at ``'['`` and multiplied the unit
over the *whole* preceding comparison, so ``mass > 0 [kg]`` died with
``TypeError: unsupported operand type(s) for *: 'bool' and 'Quantity'``
while the unit-free ``mass > zero`` evaluated fine.

The bracket belongs to the right operand: resolve the right operand with
its unit, then compare.
"""

import sysmlpy as sp

# The reporter's repro.
_REPRO = """
package P { private import SI::*;
    attribute mass = 2 [kg]; attribute zero = 0 [kg];
    assert constraint { %(expr)s } }
"""


def _result(expression):
    results = sp.check_constraints(
        sp.loads(_REPRO % {"expr": expression})).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_228_unit_literal_right_operand_compares():
    r = _result("mass > 0 [kg]")
    assert (r.value, r.error) == (True, None)


def test_issue_228_named_right_operand_unchanged():
    """Control: the unit-free comparison behaved before and must keep
    doing so after the repair."""
    r = _result("mass > zero")
    assert (r.value, r.error) == (True, None)
