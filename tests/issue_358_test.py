"""Issue #358: use case specialization must resolve an inherited actor.

``testCase :> baseCase { actor observer; }`` did not see ``baseCase``'s
members, so ``testCase.technician`` dangled.  The specialization descent
resolved the supertype against the root symbol table instead of the table
being walked, and ``baseCase`` is not a root symbol.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    use case baseCase { subject device; actor technician; }
    use case testCase :> baseCase { actor observer; }
    part worker :> testCase.technician;
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


@pytest.mark.parametrize(
    "path", ["baseCase.technician", "testCase.observer", "testCase.technician"]
)
def test_use_case_member_resolves(path):
    assert _errors(SOURCE.replace("testCase.technician", path)) == []


def test_unknown_actor_still_reports():
    assert _errors(SOURCE.replace("testCase.technician", "testCase.noSuchActor"))
