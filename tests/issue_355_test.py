"""Issue #355: the shorthand performed action needs its implicit name.

``perform Jobs::inspect;`` carries no ``UsageDeclaration`` identification, so
the usage was loaded without a name and ``station.inspect`` could not be
allocated.  Per SysML v2 section 8.3.17.14 the name is the last segment of
the reference, which is what the explicit form already produced.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    package Jobs { action inspect; }
    part station { perform Jobs::inspect; }
    part task;
    allocate task to station.inspect;
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


@pytest.mark.parametrize(
    "declaration",
    ["perform Jobs::inspect", "perform action inspect references Jobs::inspect"],
)
def test_allocation_finds_the_performed_action(declaration):
    text = SOURCE.replace("perform Jobs::inspect", declaration)
    assert _errors(text) == []


def test_unknown_performed_action_still_reports():
    text = SOURCE.replace("perform Jobs::inspect", "perform Jobs::missing")
    assert _errors(text)
