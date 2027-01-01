"""Regression tests for issue #298: ``MeasurementReferences::one``.

``one`` is the standard library's dimension-one unit —
``MeasurementReferences`` declares
``attribute one : DimensionOneUnit[1] = new DimensionOneUnit();`` and
``DimensionOneUnit`` fixes ``unitPowerFactors = ()`` — so a quantity
attached to it is dimensionless.  It is neither a pint registry entry
nor a model-declared unit, so the tree-first evaluator (#250) rejected
both of its uses:

* ``1 [one]`` raised ``Unknown unit 'one'`` → EVALUATION_ERROR, and
* a ``ConversionByConvention`` with ``:>> referenceUnit = one`` left the
  declared unit unregistered → UNSUPPORTED_EVALUATION for ``<pct>``.

``one`` must resolve as the dimensionless unit in quantity literals and
as a conversion reference, so that the reporter's ``direct``
(``whole == 1``) and ``scaled`` (``full == whole``, i.e. 100 [pct] with
``conversionFactor = 0.01`` over ``one``) both evaluate to True.
"""

import pytest

import sysmlpy as sp
from sysmlpy import ConstraintResult
from sysmlpy.usage import ureg

MODEL = """package Example {
    private import MeasurementReferences::*;
    attribute <pct> percentUnit : DimensionOneUnit {
        :>> unitConversion : ConversionByConvention {
            :>> referenceUnit = one;
            :>> conversionFactor = 0.01;
        }
    }
    attribute whole = 1 [one];
    attribute full = 100 [pct];
    constraint direct { whole == 1 }
    constraint scaled { full == whole }
}"""


def _results(src):
    results = sp.check_constraints(sp.loads(src)).results
    return {r.qualified_name.split("::")[-1]: r for r in results}


# -- (a) the quantity literal resolves -------------------------------------


def test_one_literal_is_a_dimensionless_quantity():
    model = sp.loads(MODEL)
    value = sp.evaluate_expression("1 [one]", model=model)
    assert value.magnitude == pytest.approx(1.0), value
    assert value.dimensionless, value
    assert value.units == ureg.dimensionless, value


def test_one_literal_reports_no_unknown_unit_error():
    model = sp.loads(MODEL)
    whole = sp.collect_values(model)["whole"]
    assert whole.magnitude == pytest.approx(1.0), whole
    assert whole.dimensionless, whole
    assert "Unknown unit" not in str(whole), whole


def test_one_literal_in_a_constraint_body_compares_with_a_number():
    r = _results(
        "package P {"
        " private import MeasurementReferences::*;"
        " attribute a = 1 [one];"
        " constraint c { a == 1 [one] }"
        "}"
    )["c"]
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


# -- (b) the reported model's direct constraint ---------------------------


def test_reported_direct_constraint_passes():
    r = _results(MODEL)["direct"]
    assert r.expression_text == "whole == 1", r.expression_text
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


# -- (c) the reported model's scaled constraint ---------------------------


def test_reported_scaled_constraint_passes():
    """``scaled`` evaluates in full; nothing is deferred to a follow-up.

    The conversion is actionable because its ``referenceUnit`` is the
    library's dimension-one unit: ``<pct>`` registers as
    ``0.01 * one`` = ``0.01`` dimensionless, so ``100 [pct]`` is
    ``1`` dimensionless and matches ``whole``.  Were the reference unit
    still unresolved, this test must fail as unsupported rather than
    pass silently — the assertion below pins the evaluated verdict.
    """
    r = _results(MODEL)["scaled"]
    assert r.expression_text == "full == whole", r.expression_text
    assert (r.value, r.error, r.reason) == (True, None, None), (
        r.value,
        r.error,
        r.reason,
    )


def test_conversion_over_one_is_registered_as_a_scaled_unit():
    model = sp.loads(MODEL)
    full = sp.collect_values(model)["full"]
    assert full.magnitude == pytest.approx(1.0), full
    assert full.dimensionless, full


# -- (d) negative controls -------------------------------------------------


def test_unknown_unit_is_still_rejected():
    r = _results(
        "package P {"
        " private import MeasurementReferences::*;"
        " attribute bad = 1 [not_a_unit];"
        " constraint c { bad == 1 }"
        "}"
    )["c"]
    assert r.value is None, (r.value, r.error)
    assert r.reason == ConstraintResult.EVALUATION_ERROR, r.reason
    assert "Unknown unit 'not_a_unit'" in r.error, r.error


def test_one_does_not_make_a_conversionless_unit_actionable():
    """Seeding ``one`` must not weaken the #231 declaration sentinel."""
    r = _results(
        "package P {"
        " private import MeasurementReferences::*;"
        " attribute <zz> zedUnit : DimensionOneUnit { }"
        " attribute z = 5 [zz];"
        " attribute w = 1 [one];"
        " constraint c { z == w }"
        "}"
    )["c"]
    assert r.value is None, (r.value, r.error)
    assert r.reason == ConstraintResult.UNSUPPORTED_EVALUATION, r.reason
    assert "actionable conversion" in r.error, r.error
