#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for issue #290: inherited subparts.

``check_constraints()`` reported ``Unknown name 'a.subparts'`` for a
constraint over ``Items::Item::subparts`` — a derived composite
collection every item and part occurrence inherits from the standard
library, so no model declares it.

Covers:
- (a) an inherited subpart one level up the specialization chain
- (b) an inherited subpart two levels up (the trap: a one-hop parent
  lookup passes only the first case)
- (c) a genuinely undeclared name still reports the unknown-name
  diagnostic
- (d) a locally declared feature shadows the inherited one
"""

from sysmlpy import loads
from sysmlpy.evaluator import check_constraints

# The reproducer from the issue, verbatim.
ISSUE_MODEL = """package P {
    part def Module { attribute rating = 7; }
    part def Assembly { part unitA : Module[1]; }
    part a : Assembly[1];
    assert constraint { a.unitA.rating == 7 }
    assert constraint { SequenceFunctions::size(a.subparts) > 0 }
}"""


def _report(text):
    return check_constraints(loads(text))


def test_issue_reproducer_passes():
    """The exact model from the issue: both constraints pass."""
    report = _report(ISSUE_MODEL)
    assert not report.errored, report.to_text()
    assert len(report.passed) == 2, report.to_text()
    assert "subparts" in report.to_text()


def test_inherited_subpart_depth_one():
    """(a) A subpart declared on the direct supertype is found."""
    report = _report("""package P {
        part def Module { attribute rating = 7; }
        part def Base { part unitA : Module[1]; }
        part def Assembly :> Base { }
        part a : Assembly[1];
        assert constraint { SequenceFunctions::size(a.subparts) == 1 }
        assert constraint { a.unitA.rating == 7 }
    }""")
    assert not report.errored, report.to_text()
    assert len(report.passed) == 2, report.to_text()


def test_inherited_subpart_depth_two():
    """(b) A subpart declared two supertypes up is found.

    ``unitA`` sits on ``Root``, two specializations above ``Assembly``,
    so a lookup that stops at the direct supertype resolves the
    depth-one case but misses this one.
    """
    report = _report("""package P {
        part def Module { attribute rating = 7; }
        part def Root { part unitA : Module[1]; }
        part def Base :> Root { }
        part def Assembly :> Base { }
        part a : Assembly[1];
        assert constraint { SequenceFunctions::size(a.subparts) == 1 }
        assert constraint { a.unitA.rating == 7 }
    }""")
    assert not report.errored, report.to_text()
    assert len(report.passed) == 2, report.to_text()


def test_undeclared_name_still_unknown():
    """(c) Negative control: a name nobody declares stays unknown."""
    report = _report("""package P {
        part def Module { attribute rating = 7; }
        part def Assembly { part unitA : Module[1]; }
        part a : Assembly[1];
        assert constraint { SequenceFunctions::size(a.subpartsX) > 0 }
    }""")
    assert len(report.errored) == 1, report.to_text()
    assert not report.passed, report.to_text()
    assert "Unknown name" in report.to_text()
    assert "'a.subpartsX'" in report.to_text()


def test_local_feature_shadows_inherited():
    """(d) Precedence: a locally declared feature wins over the one the
    supertype declares, and the collection counts each subpart once.
    """
    report = _report("""package P {
        part def Module { attribute rating = 7; }
        part def Base {
            attribute rating = 1;
            part unitA : Module[1];
        }
        part def Assembly :> Base {
            attribute rating = 99;
            part unitB : Module[1];
        }
        part a : Assembly[1];
        assert constraint { a.rating == 99 }
        assert constraint { SequenceFunctions::size(a.subparts) == 2 }
    }""")
    assert not report.errored, report.to_text()
    assert len(report.passed) == 2, report.to_text()
