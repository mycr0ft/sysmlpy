#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for issue #310: a sequence lambda's element is the
operand of a type test, and an enclosing name must not answer for it.

``rack.subparts->select { in x : Sensor; x istype Probe }`` reported
"cannot determine the declared type of type-test operand 'x'": the lambda
binds ``x`` to the current element, but the type test looked the name up in
the enclosing scopes, where nothing named ``x`` existed.  When an unrelated
``part x`` did exist, the same lookup found *that* part and the count came
out 2 instead of 1, a silently wrong verdict.

Covers:
- (a) the reproducer from the issue, verbatim: n == 1, no diagnostics
- (b) the leak: an outer ``part x`` no longer answers for the parameter
- (c) the complement: ``x istype Sensor`` matches both subparts
- (d) a name nobody binds is still an error (no silent scope fallback)
- (e) ``reject`` reads the same binding
"""

from sysmlpy import loads
from sysmlpy.evaluator import check_constraints

# The reproducer from the issue, verbatim.
ISSUE_MODEL = """package Demo {
  private import ControlFunctions::select;
  private import SequenceFunctions::size;
  part def Sensor;
  part def Probe :> Sensor;
  part def Rack {
    part a : Probe;
    part b : Sensor;
  }
  part rack : Rack;
  attribute n = rack.subparts->select {
    in x : Sensor;
    x istype Probe
  }->size();
  constraint checkCount { n == 1 }
}
"""


def _report(text):
    return check_constraints(loads(text))


def test_issue_reproducer_passes():
    """(a) The exact model from the issue."""
    report = _report(ISSUE_MODEL)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()


def test_enclosing_same_name_does_not_answer_for_the_parameter():
    """(b) An outer ``part x : Probe`` must not be substituted for ``x``."""
    text = ISSUE_MODEL.replace("  part rack : Rack;",
                               "  part rack : Rack;\n  part x : Probe;")
    report = _report(text)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()


def test_complement_type_matches_both_subparts():
    """(c) Negative control: ``Sensor`` is satisfied by both subparts."""
    text = ISSUE_MODEL.replace("x istype Probe", "x istype Sensor")
    text = text.replace("n == 1", "n == 2")
    report = _report(text)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()


def test_unbound_name_in_lambda_is_still_an_error():
    """(d) Negative control: a name the lambda does not bind is unknown."""
    text = ISSUE_MODEL.replace("x istype Probe", "y istype Probe")
    report = _report(text)
    assert len(report.errored) == 1, report.to_text()
    assert not report.passed, report.to_text()
    assert "y" in report.to_text(), report.to_text()


def test_reject_uses_the_same_binding():
    """(e) ``reject`` keeps the element the predicate is false for."""
    text = ISSUE_MODEL.replace("ControlFunctions::select",
                               "ControlFunctions::reject")
    report = _report(text)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()
