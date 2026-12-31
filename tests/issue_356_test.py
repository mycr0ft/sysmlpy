"""Issue #356: a qualified include must bring the included case's members in.

``include Cases::scan;`` kept the reference verbatim but never entered the
referenced use case's scope, so ``scan.specimen`` and ``scan.technician``
were unresolved until an unrelated import was added.  The include factory now
records the referenced names and the resolver descends into the target.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    package Cases { use case scan { subject specimen; actor technician; } }
    part site {
        include Cases::scan;
        part device :> scan.specimen;
        part worker :> scan.technician;
    }
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


@pytest.mark.parametrize(
    "text",
    [SOURCE, SOURCE.replace("part site", "private import Cases::scan; part site")],
    ids=["include", "also-import"],
)
def test_qualified_include_resolves(text):
    assert _errors(text) == []


def test_unknown_subject_still_reports():
    assert _errors(SOURCE.replace("scan.specimen", "scan.noSuchSubject"))
