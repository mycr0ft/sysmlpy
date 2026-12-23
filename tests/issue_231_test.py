"""Regression test for issue #231: model-declared units are never
registered, so a declared unit is silently shadowed by pint's stock
symbol of the same name.

``from sysmlpy.usage import ureg`` is pint's stock registry and the
evaluator resolved unit names against it directly.  A model-declared
``<pt>`` unit was therefore read as pint's coincidental typographic
``pt``, and ``1 [pt] == 2 [m]`` (which must be true for a
``conversionFactor = 2.0`` convention) evaluated ``False``.

Chosen semantics: units declared in the model are registered in a
model-derived registry that *shadows* pint's stock symbols; a unit with
no conversion the evaluator can act on (``ConversionByConvention``) is
not invented from pint, so it resolves to an unknown-unit error rather
than silently meaning something pint happens to spell the same.
"""

import sysmlpy as sp

# The reporter's repro.
_REPRO = """
package P { private import SI::*; private import MeasurementReferences::*;
    attribute <pt> pitch : LengthUnit {
        :>> unitConversion : ConversionByConvention {
            :>> referenceUnit = m;
            :>> conversionFactor = 2.0; } }
    attribute a = 1 [pt]; attribute b = 2 [m];
    assert constraint { a == b } }
"""


def test_issue_231_declared_unit_converts_by_convention():
    results = sp.check_constraints(sp.loads(_REPRO)).results
    assert len(results) == 1, [r.expression_text for r in results]
    r = results[0]
    assert (r.value, r.error) == (True, None)


def test_issue_231_declared_unit_without_conversion_is_not_pint():
    """Negative control: ``pt`` without a ConversionByConvention must not
    silently mean pint's stock typographic point."""
    m = sp.loads("""
package P { private import SI::*; private import MeasurementReferences::*;
    attribute <pt> pitch : LengthUnit { }
    attribute a = 1 [pt];
    assert constraint { a > 0 } }""")
    results = sp.check_constraints(m).results
    assert len(results) == 1
    r = results[0]
    assert r.value is None
    assert "declared by the model" in r.error

