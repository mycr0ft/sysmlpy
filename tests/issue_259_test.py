"""Regression tests for issue #259: quoted long unit names.

``attribute limit = 1 ['pound-force per square inch (psi)'];`` died with
EVALUATION_ERROR "Unknown unit 'pound-force per square inch (psi)':
'force' is not defined in the unit registry" — a triple-nested parser
artifact — while the equivalent quoted ``'lbf/in²'`` passed.  Quoted
long unit names must resolve to the bundled USCustomaryUnits registry
entries: the parenthetical alias is stripped and separator runs
normalized to underscores ('pound_force_per_square_inch') before the
unit is declared unknown.  Controls: the canonical ``'lbf/in²'``
spelling keeps passing and a genuinely unknown quoted name stays
unevaluable.
"""

import sysmlpy as sp
from sysmlpy import ConstraintResult

_BASE = """
package P {
  private import ScalarValues::*;
  attribute limit = 1 [%s];
  assert constraint same { limit == limit }
}
"""


def _single(src):
    results = sp.check_constraints(sp.loads(src)).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_259_quoted_psi_long_name_resolves():
    r = _single(_BASE % "'pound-force per square inch (psi)'")
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


def test_issue_259_canonical_spelling_still_passes():
    r = _single(_BASE % "'lbf/in²'")
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


def test_issue_259_unknown_quoted_name_stays_unevaluable():
    r = _single(_BASE % "'furlong per fortnight (ff)'")
    assert r.value is None, (r.value, r.error)
    assert r.reason == ConstraintResult.EVALUATION_ERROR
    assert "Unknown unit" in r.error, r.error
