"""Regression tests for issue #241: explicit ``attribute :>>`` inner
redefinitions inside a unit-conversion body lose the conversion.

Without the ``attribute`` keyword the visitor emits each
``:>> referenceUnit = m`` as a ``DefaultReferenceUsage`` carrying
``declaration`` + ``valuepart``; ``_register_unit`` collects both.
With the keyword the same lines arrive as an ``AttributeUsage`` whose
inner ``usage`` node carries ``declaration`` + ``valuepart`` —
``_register_unit`` saw neither, so ``units['pt']`` fell to the
``False`` sentinel ("declared without an actionable conversion") and
``1 [pt] == 2 [m]`` evaluated unknown.

Both spellings must register the conversion identically; a body with no
ConversionByConvention members must keep the sentinel.
"""

import sysmlpy as sp

_BASE = """
package P {
  private import SI::*;
  private import ISQ::*;
  private import MeasurementReferences::*;
  attribute <pt> pitch : LengthUnit {
    :>> unitConversion : ConversionByConvention {
      %s :>> referenceUnit = m;
      %s :>> conversionFactor = 2.0;
    }
  }
  attribute a = 1 [pt];
  attribute b = 2 [m];
  assert constraint { a == b }
}
"""


def _single(src):
    results = sp.check_constraints(sp.loads(src)).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_241_plain_form_still_converts():
    r = _single(_BASE % ("", ""))
    assert (r.value, r.error) == (True, None), (r.value, r.error)


def test_issue_241_explicit_attribute_form_converts():
    r = _single(_BASE % ("attribute", "attribute"))
    assert (r.value, r.error) == (True, None), (r.value, r.error)


def test_issue_241_mixed_forms_convert():
    """Keyword on one member only: the registration must survive the mix."""
    r = _single(_BASE % ("attribute", ""))
    assert (value := r.value) is True and r.error is None, (value, r.error)


def test_issue_241_missing_members_still_sentinel():
    """Negative control: only one of the two members -> no conversion."""
    src = _BASE.replace("      %s :>> conversionFactor = 2.0;\n", "") % ("",)
    r = _single(src)
    assert r.value is None
    assert "declared by the model" in (r.error or "")
