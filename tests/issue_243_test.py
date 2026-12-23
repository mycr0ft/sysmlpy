# Issue #243: unbound scalars are reported as structures or occurrences.
#
# An unbound typed attribute (``attribute n : Integer;`` with no value)
# is not a structure: comparisons involving it must identify the missing
# value.  Both verdicts must stay unknown (issue #232 semantics), the
# diagnostics must name n and its missing Integer value, and both must
# pass once ``bindings={'n': 1}`` supplies the value.

import sysmlpy

SRC = """\
package P {
  private import ScalarValues::*;
  requirement def Check {
    attribute n : Integer;
    require constraint { n <= 1 }
    require constraint { n == 1 }
  }
}
"""


def test_issue_243_verdicts_stay_unknown():
    model = sysmlpy.loads(SRC)
    report = sysmlpy.check_constraints(model)
    assert len(report.results) == 2
    for result in report.results:
        assert not result.passed, result.expression_text
        assert result.errored, result.expression_text


def test_issue_243_diagnostic_identifies_missing_value():
    model = sysmlpy.loads(SRC)
    report = sysmlpy.check_constraints(model)
    texts = [r.expression_text for r in report.results]
    assert len(report.results) == 2, texts
    for result in report.results:
        error = result.error or ""
        assert "'n'" in error, (result.expression_text, error)
        assert "unbound" in error, (result.expression_text, error)
        assert "no value" in error, (result.expression_text, error)
        # Issue #243: n must not be reported as a structure or an
        # occurrence.
        assert "structure" not in error, (result.expression_text, error)
        assert "occurrence" not in error, (result.expression_text, error)


def test_issue_243_binding_supplies_the_value():
    # Negative control from the report: both pass with bindings={'n': 1}.
    model = sysmlpy.loads(SRC)
    report = sysmlpy.check_constraints(model, bindings={"n": 1})
    assert len(report.results) == 2
    for result in report.results:
        assert result.passed, (result.expression_text, result.error)
