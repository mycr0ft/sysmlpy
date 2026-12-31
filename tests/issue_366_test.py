"""Issue #366: a binding endpoint that names no feature is unresolved.

``bind src = sub.msg;`` must collect both endpoints as references.  The
endpoint harvest read the direct reference of an end but not the segments of
an owned feature chain, so a dotted endpoint looked like a bare head and
``sub.missing`` was accepted.  The endpoints are now read through the chain
and a dotted endpoint must resolve segment by segment.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    action work {
        in item src;
        action sub { in item msg; }
        bind LEFT = RIGHT;
    }
}
"""


@pytest.mark.parametrize(
    "left, right, expected",
    [
        ("src", "sub.msg", []),
        ("missing", "sub.msg", ["UNRESOLVED_CONNECTOR_END"]),
        ("src", "sub.missing", ["UNRESOLVED_CONNECTOR_END"]),
    ],
)
def test_binding_endpoints_are_references(left, right, expected):
    source = SOURCE.replace("LEFT", left).replace("RIGHT", right)
    issues = sp.analyze(sp.loads(source), style_checks=False)
    assert [issue.code for issue in issues.errors] == expected


def test_unresolved_right_endpoint_reports_the_chain():
    source = SOURCE.replace("LEFT", "src").replace("RIGHT", "sub.missing")
    issues = sp.analyze(sp.loads(source), style_checks=False)
    assert issues.errors[0].reference == "sub.missing"
