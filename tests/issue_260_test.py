# Issue #260: an unbound Boolean classifies as MISSING_INPUT in every
# constraint form -- direct, negated and comparison alike.
#
# ``direct`` and ``negated`` raise the structure diagnostic with no
# operator context, so ``_eval_operand`` (issues #232/#243) cannot
# rewrite them; the check-level rewrite (#251) gives all three forms
# the same missing-input verdict as ``comparison`` already had.

import sysmlpy

REPRO = """\
package P {
  private import ScalarValues::*;
  attribute flag : Boolean;
  assert constraint direct { flag }
  assert constraint negated { not flag }
  assert constraint comparison { flag == true }
  attribute known : Boolean = true;
  assert constraint control { not known }
}
"""


def _by_name():
    results = sysmlpy.check_constraints(sysmlpy.loads(REPRO)).results
    return {r.qualified_name: r for r in results}


def test_issue_260_unbound_boolean_forms_are_missing_input():
    by_name = _by_name()
    for name in ("P::direct", "P::negated", "P::comparison"):
        result = by_name[name]
        assert result.value is None, (name, result.value, result.error)
        assert result.reason == sysmlpy.ConstraintResult.MISSING_INPUT, (
            name,
            result.reason,
            result.error,
        )
        assert "no value in this context" in (result.error or ""), (name, result.error)


def test_issue_260_bound_control_still_evaluates():
    """Control: a bound Boolean under ``not`` stays a real verdict."""
    result = _by_name()["P::control"]
    assert (result.value, result.error) == (False, None)
    assert result.failed
