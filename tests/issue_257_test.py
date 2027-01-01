"""Regression tests for issue #257: ConversionByConvention with a
non-literal ``conversionFactor``.

Only the FIRST literal of the factor was consumed, so

  :>> conversionFactor = RationalFunctions::rat(1, 100);

silently became 1.0 and ``100 [ct] == 1 [m]`` evaluated ``False`` — a
wrong verdict — while the literal ``0.01`` spelling passed.  The full
factor must be consumed (``RationalFunctions::rat(1, 100)`` and
``1.0 / 100.0`` both reduce to 0.01); a factor that cannot be reduced
in full leaves the conversion unactionable (#231 sentinel) and reports
UNSUPPORTED_EVALUATION, never a silent first-literal approximation.
"""

import sysmlpy as sp
from sysmlpy import ConstraintResult

_BASE = """
package P {
  private import ScalarValues::*;
  private import SI::*;
  private import ISQ::*;
  private import MeasurementReferences::*;
  attribute <ct> tick : LengthUnit {
    :>> unitConversion : ConversionByConvention {
      :>> referenceUnit = m;
      :>> conversionFactor = %s;
    }
  }
  attribute a = 100 [ct];
  attribute b = 1 [m];
  assert constraint same { a == b }
}
"""

_BAD = """
package P {
  private import ScalarValues::*;
  private import SI::*;
  private import ISQ::*;
  private import MeasurementReferences::*;
  attribute <ct> tick : LengthUnit {
    :>> unitConversion : ConversionByConvention {
      :>> referenceUnit = m;
      :>> conversionFactor = RationalFunctions::rat(a, b);
    }
  }
  attribute a = 100 [ct];
  attribute b = 1 [m];
  assert constraint same { a == b }
}
"""


def _single(src):
    results = sp.check_constraints(sp.loads(src)).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_257_rat_factor_converts():
    r = _single(_BASE % "RationalFunctions::rat(1, 100)")
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


def test_issue_257_arithmetic_factor_converts():
    r = _single(_BASE % "1.0 / 100.0")
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


def test_issue_257_literal_factor_still_passes():
    r = _single(_BASE % "0.01")
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


def test_issue_257_nonreducible_factor_is_unsupported_not_silent_false():
    r = _single(_BAD)
    assert r.value is None, (r.value, r.error)
    assert r.reason == ConstraintResult.UNSUPPORTED_EVALUATION
    assert "actionable conversion" in r.error, r.error
