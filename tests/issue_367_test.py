"""Issue #367: a case subject must precede the case's input parameters.

SysML p.402 makes the subject the first input parameter of a case, so
``analysis Trial { in attribute count; }`` and ``analysis Trial { in
attribute count; subject target; }`` both fail
``validateCaseUsageSubjectPosition`` while ``analysis Trial { subject target;
in attribute count; }`` passes and an empty ``analysis Trial {}`` stays legal.
The check read the item's own ``direction`` field, but a case-body usage keeps
its direction in its prefix chain, so it never saw an input parameter.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    analysis Trial { BODY }
}
"""


@pytest.mark.parametrize(
    "body, expected",
    [
        ("subject target; in attribute count;", []),
        ("in attribute count;", ["CASE_SUBJECT_PARAMETER_POSITION"]),
        ("in attribute count; subject target;", ["CASE_SUBJECT_PARAMETER_POSITION"]),
        ("subject target;", []),
        ("", []),
    ],
)
def test_case_subject_position(body, expected):
    issues = sp.analyze(sp.loads(SOURCE.replace("BODY", body)), style_checks=False)
    assert [issue.code for issue in issues.errors] == expected


def test_the_report_names_the_subject():
    source = SOURCE.replace("BODY", "in attribute count;")
    issues = sp.analyze(sp.loads(source), style_checks=False)
    assert issues.errors[0].reference == "subject"
    assert "Trial" in issues.errors[0].message
