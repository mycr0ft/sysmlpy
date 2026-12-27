"""#281/#282: an exponent inside a numeric literal is not an identifier.

``1.2E3 [m]`` is one quantity: the ``E3`` belongs to the literal.  Neither
``analyze()`` (#281) nor the evaluator (#282) may report it as a reference,
while a genuinely undeclared name or unit must still be reported.
"""

import pytest

import sysmlpy as sp
from sysmlpy.evaluator import (
    EvaluationError,
    evaluate_calculation,
    evaluate_expression,
)
from sysmlpy.usage import ureg

SOURCE = """
package P {
    private import SI::*;
    calc def echo { in x; return y = x; }
    attribute z = echo(VALUE);
}
"""

#: Issue #282's model: a calc invocation inside an analysis case.
ANALYSIS_SOURCE = """
package P {
    private import SI::*;
    calc def f { in a; return r = a; }
    analysis Test { x = f(1.5E6 [m]); }
}
"""


def _model(value):
    return sp.loads(SOURCE.replace("VALUE", value))


def _diagnostics(model):
    return [
        (i.code, i.reference)
        for i in sp.analyze(model, style_checks=False)
    ]


def _refs(value):
    """The unresolved-expression references reported for one argument."""
    return [
        ref
        for code, ref in _diagnostics(_model(value))
        if code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]


# ---------------------------------------------------------------------------
# Gate (a): the exponent is not a reference and the value is the literal's
# ---------------------------------------------------------------------------


def test_scientific_notation_without_unit_is_not_a_reference():
    for value in ("1.2E3", "1.5E6", "1.2e3", "1.5E-3"):
        assert _refs(value) == [], value


def test_scientific_notation_argument_evaluates_to_the_literal():
    values = sp.collect_values(_model("1.2E3"))
    assert values["P::z"] == pytest.approx(1200.0)
    assert evaluate_expression(
        "echo(1.2E3)", model=_model("1.2E3"), element="P"
    ) == pytest.approx(1200.0)


# ---------------------------------------------------------------------------
# Gate (b): the same, with a unit attached
# ---------------------------------------------------------------------------


def test_scientific_notation_with_unit_is_not_a_reference():
    for value in ("1.2E3 [m]", "1.5E6 [m]", "1.5E-3 [m/s]", "1e3 [m]"):
        assert _refs(value) == [], value


def test_scientific_notation_with_unit_evaluates_to_the_quantity():
    model = _model("1.2E3 [m]")
    expected = 1200.0 * ureg.meter
    values = sp.collect_values(model)
    assert values["P::z"] == expected
    assert evaluate_expression(
        "echo(1.2E3 [m])", model=model, element="P"
    ) == expected
    assert evaluate_calculation(
        model, "echo", args=[1.2e3 * ureg.meter]
    ) == expected


# ---------------------------------------------------------------------------
# Gate (c): analyze() reports no error for either reported model
# ---------------------------------------------------------------------------


def test_analyze_reports_nothing_for_the_reported_models():
    assert _diagnostics(_model("1.2E3 [m]")) == []
    assert _diagnostics(sp.loads(ANALYSIS_SOURCE)) == []


def test_plain_decimal_literal_stays_clean():
    # The working spelling from the issues, kept as a regression baseline.
    assert _diagnostics(_model("1200.0 [m]")) == []


# ---------------------------------------------------------------------------
# Gate (d): negative controls — real mistakes are still reported
# ---------------------------------------------------------------------------


def test_standalone_name_is_still_reported():
    assert _refs("E3 [m]") == ["E3"]


def test_misspelled_name_beside_a_literal_is_still_reported():
    assert _refs("1.2E3 + missing") == ["missing"]
    assert _refs("ecoh(1.2E3 [m])") == ["ecoh"]


def test_name_containing_digits_is_still_a_reference():
    assert _refs("wheel1 [m]") == ["wheel1"]


def test_misspelled_unit_is_still_reported():
    with pytest.raises(EvaluationError) as excinfo:
        evaluate_expression("1.2E3 [qqq]")
    assert "qqq" in str(excinfo.value)
