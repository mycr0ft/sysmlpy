#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for issue #291 — dotted calc arguments lose bindings.

A calculation invoked with an argument that spells out an owned feature
(``readValue(rack.sensor)``) binds its parameter to that instance, but
passing the same value through a feature whose initialiser is the dotted
path (``proxy = rack.sensor``) lost the binding: the parameter landed on
the alias's own — empty, or type-only — namespace, so the calc body
either raised ``Unknown name 's.reading'`` or read the declared type's
default instead of the bound instance's redefined value.

Two things were wrong.  The binding registration only understood a plain
``A::B`` name path, so ``proxy = rack.sensor`` never recorded an instance
reference at all; and the node lookup preferred a feature's own
namespace over the binding recorded for it, so a chain that continues
into the alias stopped there instead of walking the structure it names.

The tests pin the reported shape, the contrast with a bare-name argument
of the same value, and that a misspelled dotted reference still reports
an unknown name.
"""

from sysmlpy import loads
from sysmlpy.evaluator import check_constraints, evaluate_expression

MODEL = """
package P {
  part def Sensor {
    attribute reading : ScalarValues::Integer default 3;
  }
  part def Rack {
    part sensor : Sensor { attribute :>> reading = 9; }
  }
  calc def readValue { in s : Sensor; return r = s.reading; }
  analysis Test {
    subject rack : Rack;
    proxy = rack.sensor;
    named : Sensor = rack.sensor;
%s
  }
}
"""


def model(*bodies):
    """The issue's model with one ``assert constraint`` per body."""
    extra = "".join(
        "    assert constraint { %s }\n" % body for body in bodies
    )
    return loads(MODEL % extra)


def results(*bodies):
    """Verdict rows, one per body — values and diagnostics, not flags."""
    report = check_constraints(model(*bodies))
    assert len(report.results) == len(bodies), report.to_text()
    return report.results


def only(body):
    return results(body)[0]


def calc_value(expression):
    """Value of *expression* evaluated in the analysis scope."""
    return evaluate_expression(expression, model(), element="P::Test")


# ---------------------------------------------------------------------------
# (a) the reported dotted argument binds and the calculation evaluates
# ---------------------------------------------------------------------------


class TestReportedDottedArgument:

    def test_issue_291_repro_all_three_asserts_pass(self):
        """The issue's own program, verbatim: every check sees 9."""
        m = loads("""
package P {
  part def Sensor {
    attribute reading : ScalarValues::Integer default 3;
  }
  part def Rack { part sensor : Sensor { attribute :>> reading = 9; } }
  calc def readValue { in s : Sensor; return r = s.reading; }
  analysis Test {
    subject rack : Rack;
    proxy = rack.sensor;
    named : Sensor = rack.sensor;
    assert constraint { readValue(rack.sensor) == 9 }
    assert constraint { readValue(proxy) == 9 }
    assert constraint { readValue(named) == 9 }
  }
}
""")
        report = check_constraints(m)
        assert len(report.results) == 3, report.to_text()
        assert len(report.passed) == 3, report.to_text()
        for r in report.results:
            assert r.error is None, (r.qualified_name, r.error)
            assert r.value is True, (r.qualified_name, r.value)

    def test_parameter_binds_to_the_named_instance(self):
        """The filed diagnostic was ``Unknown name 's.reading'``."""
        r = only("readValue(rack.sensor) == 9")
        assert r.error is None, r.error
        assert r.value is True

    def test_dotted_argument_argument_value_reaches_the_body(self):
        assert calc_value("readValue(rack.sensor)") == 9

    def test_value_bound_feature_keeps_the_instance_binding(self):
        """``proxy = rack.sensor`` names that instance, not a new one."""
        assert calc_value("readValue(proxy)") == 9
        r = only("readValue(proxy) == 9")
        assert r.error is None, r.error
        assert r.value is True

    def test_typed_binding_keeps_the_bound_value_not_the_default(self):
        """``named : Sensor = rack.sensor`` must not fall back to 3."""
        assert calc_value("readValue(named)") == 9
        r = only("readValue(named) == 9")
        assert r.error is None, r.error
        assert r.value is True


# ---------------------------------------------------------------------------
# (b) the same value passed through a local attribute evaluates alike
# ---------------------------------------------------------------------------


class TestLocalAttributeContrast:

    def test_both_spellings_agree(self):
        dotted, alias = results(
            "readValue(rack.sensor) == 9",
            "readValue(proxy) == 9",
        )
        assert (dotted.error, alias.error) == (None, None)
        assert dotted.value is True
        assert alias.value is True

    def test_both_spellings_return_the_same_value(self):
        assert calc_value("readValue(proxy)") == \
            calc_value("readValue(rack.sensor)")

    def test_navigation_through_the_alias_sees_the_redefined_value(self):
        """``proxy.reading`` is the bound instance's 9, not Sensor's 3."""
        assert calc_value("proxy.reading") == 9
        assert calc_value("proxy.reading") != 3

    def test_parenthesised_dotted_argument_still_binds(self):
        """Issue #292: grouping wrappers stay transparent to binding."""
        r = only("readValue((rack.sensor)) == 9")
        assert r.error is None, r.error
        assert r.value is True

    def test_parenthesised_binding_of_a_dotted_path_binds(self):
        m = loads("""
package Q {
  part def Sensor { attribute reading = 9; }
  part def Rack { part sensor : Sensor; }
  calc def readValue { in s : Sensor; return r = s.reading; }
  analysis T {
    subject rack : Rack;
    ref part rp : Sensor = (rack.sensor);
    assert constraint { readValue(rp) == 9 }
  }
}
""")
        report = check_constraints(m)
        assert len(report.passed) == 1, report.to_text()


# ---------------------------------------------------------------------------
# (c) negative control: a misspelled dotted reference is still unknown
# ---------------------------------------------------------------------------


class TestUnknownNameStillReported:

    def test_misspelled_dotted_argument_reports_unknown_name(self):
        r = only("readValue(rack.sensorr) == 9")
        assert r.value is None
        assert r.error is not None
        assert "Unknown name" in r.error
        assert "rack.sensorr" in r.error
        assert "sensorr" in r.error

    def test_misspelled_alias_argument_reports_unknown_name(self):
        r = only("readValue(proxx) == 9")
        assert r.value is None
        assert r.error is not None
        assert "Unknown name" in r.error
        assert "proxx" in r.error

    def test_unknown_segment_inside_the_dotted_argument(self):
        r = only("readValue(rack.gone.reading) == 9")
        assert r.value is None
        assert r.error is not None
        assert "Unknown name" in r.error
        assert "gone" in r.error

    def test_misspelled_reference_is_not_reported_as_a_pass(self):
        report = check_constraints(model("readValue(rack.sensorr) == 9"))
        assert report.passed == []
        assert len(report.results) == 1
        assert report.results[0].value is None
