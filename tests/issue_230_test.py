"""Regression test for issue #230: quotation marks leak into unit names.

``_unit_name_from`` joined the visitor's name fragments verbatim,
including the spelling quotes, so ``2 ['kg']`` handed pint the unit
``'kg`` and evaluation failed with
``Unknown unit "''kg': missing operand"`` while ``[kg]`` worked.

The spelling quotes are stripped before the name reaches the unit
registry.
"""

import sysmlpy as sp

_REPRO = """
package P { private import SI::*;
    attribute a = 2 [%(unit)s]; attribute b = 1 [%(unit)s];
    assert constraint { a > b } }
"""


def _result(unit):
    results = sp.check_constraints(
        sp.loads(_REPRO % {"unit": unit})).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_230_quoted_spelling_unit_resolves():
    r = _result("'kg'")
    assert (r.value, r.error) == (True, None)


def test_issue_230_unquoted_unit_unchanged():
    """Control: the normal spelling behaved before and keeps doing so."""
    r = _result("kg")
    assert (r.value, r.error) == (True, None)
