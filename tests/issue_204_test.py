"""Regression test for issue #204: a view that subsets a member of the
library rendering it declares (`rendering r :> Views::asElementTable { view
v :> columnView; }`) warned ``IMPLICIT_LIBRARY_IMPORT`` on the bare member
name, while the fully qualified spelling resolved.  The context-type lookup
walks model definitions only; the member lives on a library rendering usage
(`Views::asElementTable::columnView` is in the library index).  A misspelled
target must still report ``UNDEFINED_SYMBOL``, and a model-local rendering
stays clean.
"""

import sysmlpy as sp

_SRC = """
package P {{
    rendering r :> Views::asElementTable {{
        view v :> {target};
    }}
}}
"""


def _issues(text):
    return [
        (i.code, i.reference)
        for i in sp.analyze(sp.loads(text), style_checks=False)
        if i.severity in ("error", "warning")
    ]


def test_issue_204_library_rendering_member_resolves():
    for target in ("columnView", "Views::asElementTable::columnView"):
        assert _issues(_SRC.format(target=target)) == [], target


def test_issue_204_misspelled_target_still_flagged():
    codes = [code for code, _ref in _issues(_SRC.format(target="missingColumn"))]
    assert "UNDEFINED_SYMBOL" in codes, codes


def test_issue_204_model_local_rendering_control_clean():
    assert _issues("""
    package P {
        rendering def R { view columnView; }
        rendering r : R { view v :> columnView; }
    }
    """) == []
