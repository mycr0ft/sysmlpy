# Issue #325: quoted feature names as constraint operands.
#
# ``part 'test box' { attribute n : ScalarValues::Integer; }`` declares a
# feature whose name is a quoted token.  ``assert constraint c { 'test
# box'.n > 0 }`` refers to the same unbound attribute as the unquoted
# spelling, so the diagnostic must be the same MISSING_INPUT report --
# not ``EVALUATION_ERROR "'test box'.n is a structure, not a value"``
# produced when the operand path fails to resolve.

import sysmlpy

QUOTED = ("box", "'box'", "'test box'")


def _model(name, value=None):
    bound = "" if value is None else f" = {value}"
    return f"""\
package P {{
    part {name} {{ attribute n : ScalarValues::Integer{bound}; }}
    assert constraint c {{ {name}.n > 0 }}
}}
"""


def _result(name, value=None):
    report = sysmlpy.check_constraints(sysmlpy.loads(_model(name, value)))
    (row,) = report.results
    return row


def test_issue_325_quoted_owner_reports_missing_input():
    for name in QUOTED:
        row = _result(name)
        assert row.value is None, (name, row.value)
        assert row.reason == "MISSING_INPUT", (name, row.reason, row.error)
        assert "n" in (row.error or ""), (name, row.error)


def test_issue_325_quoted_owner_with_bound_value_passes():
    for name in QUOTED:
        row = _result(name, 1)
        assert row.error is None, (name, row.error)
        assert row.value is True, (name, row.value, row.reason)


def test_issue_325_unknown_feature_is_not_silently_true():
    # Control: widening the operand grammar must not turn a name that is
    # not declared anywhere into a passing check.
    for name in ("nope", "'nope'", "'no such box'"):
        row = _result(name)
        assert row.value is not True, (name, row.value)
        assert row.value is None, (name, row.value)
        assert row.reason == "MISSING_INPUT", (name, row.reason, row.error)
