"""Regression test for issue #233: paired-operator chain layers only used
their first operand.

``_eval_chain`` read ``node.get("operation")``, but the visitor emits
OrExpression/XorExpression/ImpliesExpression operators as paired
operator/operand lists, so the operator list came back empty and the
chain fell back to its first operand:

    false or true       ->  False
    false xor true      ->  False
    false implies true  ->  False
    true implies false  ->  True

The chain now walks the paired operators like the existing
ExponentiationExpression branch; material implication is applied in
``_apply_binary``.  (#234 is the byte-identical duplicate; its fix is
the same change.)
"""

import sysmlpy as sp

_REPRO = """
package P {
    assert constraint { %(expr)s } }
"""


def _result(expression):
    results = sp.check_constraints(
        sp.loads(_REPRO % {"expr": expression})).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_233_disjunction_uses_both_operands():
    assert (_result("false or true").value) is True
    assert (_result("true or false").value) is True


def test_issue_233_xor_uses_paired_operators():
    assert (_result("false xor true").value) is True
    assert (_result("true xor false").value) is True
    assert (_result("true xor true").value) is False


def test_issue_233_implication_material():
    assert (_result("false implies true").value) is True
    assert (_result("true implies false").value) is False
    assert (_result("false implies false").value) is True
    assert (_result("true implies true").value) is True


def test_issue_233_conjunctions_unchanged():
    """Controls: and-chains behaved before and must keep doing so."""
    assert (_result("false and true").value) is False
    assert (_result("true and false").value) is False
