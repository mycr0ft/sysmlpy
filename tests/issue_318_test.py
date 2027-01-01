# Issue #318: an unbound analysis subject yields no definite subpart count.
#
# ``subject target : Box`` names the occurrence the case is run against;
# nothing supplies it in the model, so ``countParts(target)`` — and with it
# ``size(target.subparts)`` — depends on a value that is not there.  On
# 0.119.2 the subject's declared type stood in for the missing occurrence
# and both ``> 0`` and ``== 0`` came back with a definite verdict
# (``False`` / ``True``).  The unbound case must classify as
# ``MISSING_INPUT`` instead; a subject bound to an empty part still counts
# zero, and a subject nothing asserts about still yields no results.

from sysmlpy import ConstraintResult
import sysmlpy

SRC = """\
package P {
  part def Box;
  calc def countParts { in x : Box; return n = size(x.subparts); }
  analysis def CheckBox {
    subject target : Box;
    assert constraint positive { countParts(target) > 0 }
    assert constraint empty { countParts(target) == 0 }
  }
}
"""

BOUND_EMPTY = SRC.replace(
    "subject target : Box;", "part box : Box;\n    subject target : Box = box;"
)

NO_ASSERT = """\
package P {
  part def Box;
  analysis def CheckBox {
    subject target : Box;
  }
}
"""


def test_issue_318_unbound_subject_is_a_missing_input():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    texts = [r.expression_text for r in report.results]
    assert len(report.results) == 2, texts
    for result in report.results:
        assert result.reason == ConstraintResult.MISSING_INPUT, (
            result.expression_text,
            result.reason,
            result.error,
        )
        assert result.value is None, (result.expression_text, result.value)
        # a missing input is neither a pass nor a failure
        assert not result.passed and not result.failed, result.expression_text


def test_issue_318_unbound_subject_names_the_missing_subject():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    for result in report.results:
        assert result.error is not None
        assert "target" in result.error, result.error
        assert "unbound subject" in result.error, result.error


def test_issue_318_bound_empty_subject_still_counts_zero():
    # Control: the same model with the subject bound to an empty box keeps
    # a definite answer — no subparts really is zero.
    report = sysmlpy.check_constraints(sysmlpy.loads(BOUND_EMPTY))
    by_text = {r.expression_text: r for r in report.results}
    empty = by_text["countParts(target) == 0"]
    positive = by_text["countParts(target) > 0"]
    assert empty.error is None, empty.error
    assert empty.passed and empty.value is True
    assert positive.failed and positive.value is False


def test_issue_318_unasserted_unbound_subject_yields_no_results():
    # Control: nothing is asserted, so nothing is evaluated — an unbound
    # subject alone must not turn into an error.
    report = sysmlpy.check_constraints(sysmlpy.loads(NO_ASSERT))
    assert report.results == []
