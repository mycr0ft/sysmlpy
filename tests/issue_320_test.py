# Issue #320: a renamed redefinition is one subpart, not two.
#
# ``part unitA : Machine { part drive : Motor :>> motor; }`` redefines the
# inherited ``motor`` member, so ``unitA`` has a single subpart reachable as
# both ``unitA.drive`` and ``unitA.motor``.  On 0.119.2 the collection merged
# the type-declared ``motor`` with the usage-declared ``drive`` and counted
# two, so ``size(unitA.subparts) == 1`` was False even though
# ``unitA.drive == unitA.motor`` confirmed they are the same occurrence.

import sysmlpy

SRC = """\
package P {
  part def Motor;
  part def Machine { part motor : Motor; }
  part unitA : Machine { part drive : Motor :>> motor; }
  assert constraint same { size(unitA.drive.subparts) == size(unitA.motor.subparts) }
  assert constraint single { size(unitA.subparts) == 1 }
}
"""

TWO_DISTINCT = """\
package P {
  part def Motor;
  part def Pump;
  part def Machine { part motor : Motor; }
  part unitA : Machine { part drive : Motor :>> motor; part pump : Pump; }
  assert constraint two { size(unitA.subparts) == 2 }
}
"""

RENAMED_ONLY = """\
package P {
  part def Motor;
  part def Machine { part motor : Motor; }
  part unitA : Machine { part drive : Motor :>> motor; }
  assert constraint one { size(unitA.subparts) == 1 }
  assert constraint nottwo { size(unitA.subparts) == 2 }
}
"""


def test_issue_320_redefinition_does_not_double_count():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    by_text = {r.expression_text: r for r in report.results}
    single = by_text["size(unitA.subparts) == 1"]
    assert single.error is None, single.error
    assert single.passed and single.value is True, (single.value, single.reason)


def test_issue_320_redefined_member_is_the_same_occurrence():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    by_text = {r.expression_text: r for r in report.results}
    same = by_text["size(unitA.drive.subparts) == size(unitA.motor.subparts)"]
    assert same.passed, (same.value, same.reason)


def test_issue_320_count_is_exactly_one_not_two():
    report = sysmlpy.check_constraints(sysmlpy.loads(RENAMED_ONLY))
    by_text = {r.expression_text: r for r in report.results}
    assert by_text["size(unitA.subparts) == 1"].value is True
    assert by_text["size(unitA.subparts) == 2"].value is False


def test_issue_320_two_genuinely_distinct_subparts_still_count_two():
    # Control: only the redefined member is collapsed; an additional part
    # really is a second subpart.
    report = sysmlpy.check_constraints(sysmlpy.loads(TWO_DISTINCT))
    by_text = {r.expression_text: r for r in report.results}
    two = by_text["size(unitA.subparts) == 2"]
    assert two.error is None, two.error
    assert two.passed and two.value is True, (two.value, two.reason)
