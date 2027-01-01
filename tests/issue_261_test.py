"""Regression tests for issue #261: ConversionByPrefix units.

A unit declared with a ConversionByPrefix —

  attribute <klen> kiloLength : LengthUnit {
    :>> unitConversion : ConversionByPrefix {
      :>> prefix = kilo;
      :>> referenceUnit = m;
    }
  }

— carried no numeric conversionFactor, so registration saw no factor,
left the unit unregistered, and ``1 [klen] == 1000 [m]`` died with
EVALUATION_ERROR "Unknown unit 'klen': ... declared by the model
without an actionable conversion".  The declared SI prefix must be
applied over the reference unit (kilo over m -> 1000 m), so the
comparison evaluates True.  A prefix the model does not declare as a
SI prefix keeps the conversion unactionable — an unevaluable, non-error
verdict (#231/#257 sentinel).
"""

import sysmlpy as sp
from sysmlpy import ConstraintResult

_BASE = """
package P {
  private import ScalarValues::*;
  private import SI::*;
  private import ISQ::*;
  private import MeasurementReferences::*;
  attribute <klen> kiloLength : LengthUnit {
    :>> unitConversion : ConversionByPrefix {
      :>> prefix = %s;
      :>> referenceUnit = m;
    }
  }
  attribute a = 1 [klen];
  attribute b = 1000 [m];
  assert constraint same { a == b }
}
"""


def _single(src):
    results = sp.check_constraints(sp.loads(src)).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_261_kilo_prefix_converts():
    r = _single(_BASE % "kilo")
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


def test_issue_261_unknown_prefix_stays_unevaluable():
    r = _single(_BASE % "quibble")
    assert r.value is None, (r.value, r.error)
    assert r.reason == ConstraintResult.UNSUPPORTED_EVALUATION
    assert "actionable conversion" in r.error, r.error
