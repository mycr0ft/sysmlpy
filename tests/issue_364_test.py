"""Issue #364: a positional parameter redefinition must keep its direction.

KerML p.193 makes ``:>>`` redefines by position, and p.201 keeps the declared
direction, so ``action work : Job { out reply :>> reply; }`` redefines the
*first* parameter (``in request``) with an ``out`` parameter.  The Pilot
reports one ``validateRedefinitionDirectionConformance`` error for that body
and two when both parameters swap directions.  The redefinition check looked
only at types and skipped untyped parameters, so all three bodies were clean.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    action def Job { in request; out reply; }
    action work : Job { BODY }
}
"""


@pytest.mark.parametrize(
    "body, expected",
    [
        ("in request :>> request; out reply :>> reply;", 0),
        ("out reply :>> reply;", 1),
        ("out reply :>> reply; in request :>> request;", 2),
    ],
)
def test_redefined_parameter_direction(body, expected):
    issues = sp.analyze(
        sp.loads(SOURCE.replace("BODY", body)), style_checks=False
    )
    codes = [issue.code for issue in issues.errors]
    assert codes.count("REDEFINITION_DIRECTION_CONFLICT") == expected
    assert codes == ["REDEFINITION_DIRECTION_CONFLICT"] * expected


def test_matching_directions_are_clean():
    issues = sp.analyze(sp.loads(SOURCE.replace("BODY", "")), style_checks=False)
    assert [(issue.code, issue.reference) for issue in issues.errors] == []
