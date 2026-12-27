#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for issue #292 — parentheses break navigation.

A bound part reference initialised with a parenthesised expression
(``ref part sensor : Sensor = (probe)``) could not be navigated, while
the same reference without the parentheses worked: the evaluator matched
the operand on its node kind and missed the grouping wrapper the visitor
puts around a parenthesised expression.  Parentheses only group — a
parenthesised expression has the same value as the unparenthesised one
(KerML 1.0 §7.4.9.3) — so navigation must look through the wrapper.

The tests pin both directions: the reported spelling now evaluates like
the plain one, and parentheses still group (they were not made inert).
"""

from sysmlpy import loads
from sysmlpy.evaluator import (
    check_constraints,
    evaluate_expression,
    _grouped_expression,
    _parse_expression_text,
    _split_grouped_navigation,
)

BOUND = """package P {
    part def Sensor {
        attribute reading = 7;
        attribute limit = 10;
    }
    part def Rack {
        part probe : Sensor;
        ref part sensor : Sensor = %s;
    }
    part rack : Rack;
%s}"""


def bound_model(initialiser="(probe)", *bodies):
    """Package ``P`` with *initialiser* on the ref part, plus asserts."""
    extra = "".join(
        "    assert constraint { %s }\n" % body for body in bodies
    )
    return loads(BOUND % (initialiser, extra))


def snapshot(initialiser, *bodies):
    """Verdict rows for *bodies* — values and diagnostics, not just flags."""
    report = check_constraints(bound_model(initialiser, *bodies))
    return [
        (r.qualified_name, r.value, r.error) for r in report.results
    ]


def only(initialiser, body):
    report = check_constraints(bound_model(initialiser, body))
    assert len(report.results) == 1, report.to_text()
    return report.results[0]


BOOLEAN_BODIES = (
    "rack.sensor.reading == 7",
    "rack.sensor.reading > 6",
    "(rack.sensor.reading) == 7",
    "(rack).sensor.reading == 7",
)


# ---------------------------------------------------------------------------
# (a) the reported spelling evaluates
# ---------------------------------------------------------------------------


class TestReportedSpelling:

    def test_issue_292_repro_both_asserts_pass(self):
        """The issue's own program: both constraints pass."""
        m = loads("""
package P {
  part def Sensor { attribute reading = 7; }
  part def Rack {
    part probe : Sensor;
    ref part sensor : Sensor = (probe);
  }
  part rack : Rack;
  assert constraint { rack.probe.reading == 7 }
  assert constraint { rack.sensor.reading == 7 }
}
""")
        report = check_constraints(m)
        assert len(report.results) == 2
        assert report.errored == [] or len(report.errored) == 0
        assert len(report.passed) == 2
        for r in report.results:
            assert r.error is None, r.error

    def test_navigation_through_parenthesised_binding(self):
        """The filed diagnostic was ``Cannot chain into value 'sensor'``."""
        r = only("(probe)", "rack.sensor.reading == 7")
        assert r.error is None, r.error
        assert r.value is True

    def test_chain_reaches_the_bound_part_value(self):
        model = bound_model("(probe)")
        assert evaluate_expression(
            "rack.sensor.reading", model, element="P::Rack") == 7

    def test_other_features_of_the_bound_part_are_reachable(self):
        model = bound_model("(probe)")
        assert evaluate_expression(
            "rack.sensor.limit", model, element="P::Rack") == 10


# ---------------------------------------------------------------------------
# (b) the unparenthesised spelling still evaluates identically
# ---------------------------------------------------------------------------


class TestPlainSpellingContrast:

    def test_both_spellings_agree(self):
        plain = snapshot("probe", *BOOLEAN_BODIES)
        wrapped = snapshot("(probe)", *BOOLEAN_BODIES)
        assert len(plain) == len(BOOLEAN_BODIES)
        assert plain == wrapped
        for name, value, error in wrapped:
            assert error is None, (name, error)
            assert value is True, (name, value)

    def test_whitespace_inside_parentheses_is_transparent(self):
        assert snapshot("( probe )", *BOOLEAN_BODIES) == \
            snapshot("probe", *BOOLEAN_BODIES)

    def test_plain_binding_value_unchanged(self):
        model = bound_model("probe")
        assert evaluate_expression(
            "rack.sensor.reading", model, element="P::Rack") == 7


# ---------------------------------------------------------------------------
# (c) negative control: parentheses still group
# ---------------------------------------------------------------------------


class TestGroupingStillWorks:
    """If parentheses had been made inert these values would change."""

    def test_arithmetic_precedence_is_unchanged(self):
        model = bound_model("probe")
        assert evaluate_expression(
            "(2 + 3) * 4", model, element="P::Rack") == 20
        assert evaluate_expression(
            "2 + 3 * 4", model, element="P::Rack") == 14
        assert evaluate_expression(
            "(2 + 3) * (4 + 1)", model, element="P::Rack") == 25

    def test_boolean_grouping_is_unchanged(self):
        model = bound_model("probe")
        assert evaluate_expression(
            "(true or false) and false", model, element="P::Rack") is False
        assert evaluate_expression(
            "true or (false and false)", model, element="P::Rack") is True

    def test_grouped_arithmetic_in_a_constraint(self):
        r = only("probe", "(2 + 3) * 4 == 20")
        assert r.error is None, r.error
        assert r.value is True
        flat = only("probe", "(2 + 3) * 4 == 14")
        assert flat.value is False

    def test_grouped_comparison_operand_is_unchanged(self):
        r = only("probe", "(rack.sensor.reading + 1) == 8")
        assert r.error is None, r.error
        assert r.value is True

    def test_collection_literal_is_not_unwrapped(self):
        """``(1, 2, 3)`` is a sequence, not a grouping — stays opaque."""
        model = bound_model("probe")
        assert evaluate_expression(
            "(1, 2, 3)->size()", model, element="P::Rack") == 3

    def test_operator_expression_has_no_name_path(self):
        """``(1 + 2)`` groups an operator expression, not a name."""
        expr = _parse_expression_text("(1 + 2)")
        inner = _grouped_expression(expr)
        # The wrapper is peeled, but the operator inside it is visible:
        # nothing here may be read back as a feature name path.
        assert inner is not None
        assert inner.get("name") == "ConditionalExpression"
        assert _grouped_expression(inner) is None


# ---------------------------------------------------------------------------
# (d) nested parentheses, and navigation through a grouped operand
# ---------------------------------------------------------------------------


class TestNestedAndGroupedOperands:

    def test_two_levels_of_binding_parentheses(self):
        assert snapshot("((probe))", *BOOLEAN_BODIES) == \
            snapshot("probe", *BOOLEAN_BODIES)

    def test_three_levels_of_binding_parentheses(self):
        assert snapshot("(((probe)))", *BOOLEAN_BODIES) == \
            snapshot("probe", *BOOLEAN_BODIES)

    def test_navigation_through_parenthesised_operand(self):
        """``(a.b).c`` — the glued spelling the visitor leaves (#292)."""
        r = only("probe", "(rack.sensor).reading == 7")
        assert r.error is None, r.error
        assert r.value is True

    def test_navigation_from_short_group(self):
        r = only("probe", "(rack).sensor.reading == 7")
        assert r.error is None, r.error
        assert r.value is True

    def test_doubly_grouped_operand(self):
        model = bound_model("probe")
        assert evaluate_expression(
            "((rack.sensor)).reading", model, element="P::Rack") == 7

    def test_grouped_operand_still_evaluates_group_first(self):
        r = only("probe", "(rack.sensor.reading + 1) * 2 == 16")
        assert r.error is None, r.error
        assert r.value is True

    def test_evaluate_expression_sees_through_the_wrapper(self):
        model = bound_model("(probe)")
        assert evaluate_expression(
            "(rack.sensor).reading", model, element="P::Rack") == 7
        assert evaluate_expression(
            "rack.sensor.reading", model, element="P::Rack") == 7


# ---------------------------------------------------------------------------
# helpers behind the fix
# ---------------------------------------------------------------------------


class TestGroupingHelpers:

    def test_grouped_expression_peels_one_level(self):
        inner = _grouped_expression(_parse_expression_text("(probe)"))
        assert inner is not None
        assert _grouped_expression(_parse_expression_text("probe")) is None

    def test_split_grouped_navigation(self):
        assert _split_grouped_navigation("(rack.sensor).reading == 7") == \
            ("rack.sensor", ".reading == 7")
        assert _split_grouped_navigation("(x).y") == ("x", ".y")
        assert _split_grouped_navigation("(1, 2, 3)") is None
        assert _split_grouped_navigation("rack.sensor") is None
        assert _split_grouped_navigation("(1, 2, 3)->size()") is None
