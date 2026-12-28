#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for issue #311: an empty composite feature is not a
subpart.

``part modules : Module[*] default null`` was counted as one occurrence by
``Items::Item::subparts``, so a rack with no modules reported
``subparts->size() == 1``.  The multiplicity's lower bound is the number of
instances the feature contributes: ``[*]`` and ``[0..3]`` contribute none,
``[0]`` contributes none, and a required feature still contributes at least
one.

Covers:
- (a) the reproducer from the issue, verbatim: n == 0
- (b) the two other spellings the issue names: ``Module[*] = null``,
  ``Module[0]``
- (c) a required subpart still counts one (the negative control that the
  fix cannot pass by counting nothing)
- (d) a bounded count ``[3]`` still contributes three
- (e) ``[1..*]`` is required once, not zero
"""

from sysmlpy import loads
from sysmlpy.evaluator import check_constraints

# The reproducer from the issue, verbatim.
ISSUE_MODEL = """package Demo {
  private import SequenceFunctions::size;
  part def Module;
  part def Rack {
    part modules : Module[*] default null;
  }
  part rack : Rack;
  attribute n = SequenceFunctions::size(rack.subparts);
  assert constraint { n == 0 }
}
"""


def _report(text):
    return check_constraints(loads(text))


def _count(mult='', init=''):
    declaration = f'part m : Module{mult}{init};'
    text = (f'package P {{\n'
            f'  private import SequenceFunctions::size;\n'
            f'  part def Module;\n'
            f'  part def Rack {{ {declaration} }}\n'
            f'  part rack : Rack;\n'
            f'  attribute n = SequenceFunctions::size(rack.subparts);\n'
            f'  assert constraint {{ n == 0 }}\n'
            f'}}')
    return _report(text)


def test_issue_reproducer_is_empty():
    """(a) The exact model from the issue: no modules, n == 0."""
    report = _report(ISSUE_MODEL)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()


def test_other_empty_spellings():
    """(b) ``[*] = null`` and ``[0]`` are empty too."""
    for mult, init in (('[*]', ' = null'), ('[0]', '')):
        report = _count(mult, init)
        assert not report.errored, (mult, report.to_text())
        assert len(report.passed) == 1, (mult, report.to_text())


def test_required_subpart_still_counts_one():
    """(c) Negative control: no multiplicity is one required instance."""
    text = ('package P {\n'
            '  private import SequenceFunctions::size;\n'
            '  part def Module;\n'
            '  part def Rack { part m : Module; }\n'
            '  part rack : Rack;\n'
            '  assert constraint { SequenceFunctions::size(rack.subparts) == 1 }\n'
            '  assert constraint { SequenceFunctions::size(rack.subparts) == 0 }\n'
            '}')
    report = _report(text)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()
    assert len(report.failed) == 1, report.to_text()


def test_bounded_count_still_contributes_three():
    """(d) ``[3]`` is three instances, not one and not zero."""
    text = ('package P {\n'
            '  private import SequenceFunctions::size;\n'
            '  part def Module;\n'
            '  part def Rack { part m : Module[3]; }\n'
            '  part rack : Rack;\n'
            '  assert constraint { SequenceFunctions::size(rack.subparts) == 3 }\n'
            '}')
    report = _report(text)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()


def test_open_lower_bound_is_required_once():
    """(e) ``[1..*]`` still contributes its lower bound."""
    text = ('package P {\n'
            '  private import SequenceFunctions::size;\n'
            '  part def Module;\n'
            '  part def Rack { part m : Module[1..*]; }\n'
            '  part rack : Rack;\n'
            '  assert constraint { SequenceFunctions::size(rack.subparts) == 1 }\n'
            '}')
    report = _report(text)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 1, report.to_text()
