"""Regression test for issue #154: an allocation end typed by an
unresolvable definition was reported twice — once as UNDEFINED_SYMBOL by
the general reference check and once as ALLOCATION_END_TYPE_UNRESOLVED by
the allocation scope check. One end must produce one error; the checks
agree by source reference.
"""

import sysmlpy as sp

_SOURCE = """
package P {
    item def T;
    allocation def A {
        end x : T;
        allocate x to y;
        end y : Missing;
    }
}
"""


def test_issue_154_one_error_per_unresolved_end_type():
    issues = sp.analyze(sp.loads(_SOURCE), style_checks=False)
    assert [(i.code, i.reference) for i in issues] == [
        ("UNDEFINED_SYMBOL", "Missing"),
    ]


def test_issue_154_two_bad_ends_two_errors():
    source = """
    package P {
        item def T;
        allocation def A {
            end x : Missing1;
            end y : Missing2;
        }
    }
    """
    issues = sp.analyze(sp.loads(source), style_checks=False)
    assert [(i.code, i.reference) for i in issues] == [
        ("UNDEFINED_SYMBOL", "Missing1"),
        ("UNDEFINED_SYMBOL", "Missing2"),
    ]
