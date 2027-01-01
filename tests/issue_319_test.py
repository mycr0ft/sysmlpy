# Issue #319: direct ``subparts`` navigation must honour a bound subject.
#
# ``subject target : Box = box`` binds the case subject to the ``box``
# occurrence, whose type ``Packed`` declares one subpart.  On 0.119.2 the
# calc-mediated form ``countParts(target)`` counted one (the argument binds
# the occurrence) while the direct chain ``size(target.subparts)`` navigated
# the *declared* type ``Box`` — which has no subparts — and reported zero.
# Both spellings must agree, and the bound occurrence's structure wins over
# the declared base type.

import sysmlpy

SRC = """\
package P {
  part def Box;
  part def Packed :> Box { part itemA; }
  part box : Packed;
  calc def countParts { in x : Box; return n = size(x.subparts); }
  analysis test {
    subject target : Box = box;
    assert constraint direct { size(target.subparts) == 1 }
    assert constraint viaCalc { countParts(target) == 1 }
  }
}
"""

TWO_SUBPARTS = (
    SRC.replace("part itemA;", "part itemA; part itemB;")
    .replace("size(target.subparts) == 1", "size(target.subparts) == 2")
    .replace("countParts(target) == 1", "countParts(target) == 2")
)


def test_issue_319_direct_navigation_sees_the_bound_occurrence():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    by_text = {r.expression_text: r for r in report.results}
    assert len(report.results) == 2, list(by_text)
    direct = by_text["size(target.subparts) == 1"]
    assert direct.error is None, direct.error
    assert direct.passed and direct.value is True, (direct.value, direct.reason)


def test_issue_319_direct_and_calc_spellings_agree():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    by_text = {r.expression_text: r for r in report.results}
    direct = by_text["size(target.subparts) == 1"]
    via_calc = by_text["countParts(target) == 1"]
    assert direct.value == via_calc.value, (direct.value, via_calc.value)
    assert via_calc.passed, (via_calc.value, via_calc.reason)


def test_issue_319_bound_occurrence_with_two_subparts_counts_two():
    # Control: the binding is followed, not short-circuited — two genuinely
    # distinct subparts of the bound occurrence still count two.
    report = sysmlpy.check_constraints(sysmlpy.loads(TWO_SUBPARTS))
    by_text = {r.expression_text: r for r in report.results}
    direct = by_text["size(target.subparts) == 2"]
    assert direct.error is None, direct.error
    assert direct.passed and direct.value is True, (direct.value, direct.reason)
