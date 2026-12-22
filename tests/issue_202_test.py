"""Regression test for issue #202: a redefined allocation end with a missing
type was reported twice — once by the general reference check
(``UNDEFINED_SYMBOL``) and once by ``_allocation_issues()``
(``ALLOCATION_END_TYPE_UNRESOLVED``).  Issue #154 skipped the second check
for plain ends, but redefinition ends load as children too, so the same
declaration reaches both checks.  One declaration must produce one
diagnostic; each distinct missing end stays reported and a resolved
control stays clean.
"""

import sysmlpy as sp

_SRC = """
package P {{
    item def T;
    allocation def A {{
        end x : T :>> source;
        end y : {missing} :>> target;
    }}
}}
"""


def _codes(text):
    model = sp.loads(text)
    return [
        (i.code, i.reference)
        for i in sp.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_issue_202_missing_end_reported_once():
    issues = _codes(_SRC.format(missing="Missing"))
    assert len(issues) == 1, issues
    assert issues[0][1] == "Missing"


def test_issue_202_each_distinct_end_reported():
    issues = _codes("""
    package P {
        item def T;
        allocation def A {
            end x : MissingX :>> source;
            end y : MissingY :>> target;
        }
    }
    """)
    refs = sorted(ref for _code, ref in issues)
    assert refs == ["MissingX", "MissingY"], issues


def test_issue_202_resolved_control_clean():
    assert _codes(_SRC.format(missing="T")) == []
