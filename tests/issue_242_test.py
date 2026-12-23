"""Regression tests for issue #242: comparisons over offset units
(``['°C']``, ``[dB]``) are rejected as unknown units.

``_apply_unit`` used ``value * unit``, and pint refuses the multiplicative
use of a non-multiplicative (offset) unit, raising
``TypeError: Ambiguous operation with offset unit (degree_Celsius)``.
The handler turned that into ``Cannot apply unit …``, which an outer
handler promoted to ``Unknown unit`` — so the whole constraint reported
unknown although the comparison is perfectly well defined.  Comparisons
(as opposed to *, / on absolute quantities) never mix scales, so
constructing ``ureg.Quantity(value, unit)`` is the correct form for a
scalar operand.

Preserved distinctions (reporter's ask):
- ``2 ['°C'] < 3 ['°C']`` compares two absolute temperatures; pint's
  ``degree_Celsius`` scale handles it.
- A *difference* of Celsius quantities must remain a plain kelvin delta
  (pint's own behavior once quantities exist), so no Fahrenheit- or
  delta-conversion ambiguity is introduced.
- Arithmetic that is genuinely scale-ambiguous must keep failing; only
  unit application to a scalar value is relaxed.
"""

import sysmlpy as sp

_REPRO = """
package P {
  private import SI::*;
  attribute a = 2 ['°C'];
  attribute b = 3 ['°C'];
  attribute c = 2 [dB];
  attribute d = 3 [dB];
  assert constraint temp { a < b }
  assert constraint sound { c < d }
}
"""


def _results(src):
    return sp.check_constraints(sp.loads(src)).results


def test_issue_242_celsius_comparison_passes():
    results = _results("""
package P {
  private import SI::*;
  attribute a = 2 ['°C'];
  attribute b = 3 ['°C'];
  assert constraint temp { a < b }
}
""")
    assert [r.expression_text for r in results] == ["a < b"]
    for r in results:
        assert (r.value, r.error) == (True, None), (r.value, r.error)


def test_issue_242_decibel_comparison_passes():
    results = _results("""
package P {
  private import SI::*;
  attribute c = 2 [dB];
  attribute d = 3 [dB];
  assert constraint sound { c < d }
}
""")
    assert [r.expression_text for r in results] == ["c < d"]
    for r in results:
        assert (r.value, r.error) == (True, None), (r.value, r.error)


def test_issue_242_repro_both():
    results = _results(_REPRO)
    assert [r.expression_text for r in results] == ["a < b", "c < d"]
    for r in results:
        assert (r.value, r.error) == (True, None), (r.value, r.error)


def test_issue_242_misaligned_dimensions_still_fail():
    """Negative control: 2 °C < 3 m must not silently pass."""
    r = _results("""
package P {
  private import SI::*;
  attribute a = 2 ['°C'];
  attribute b = 3 [m];
  assert constraint x { a < b }
}
""")[0]
    assert r.value is None
    assert r.error
