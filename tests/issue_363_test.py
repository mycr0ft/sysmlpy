"""Issue #363: a shorthand include must keep its redefinition on round trip.

``include nextCase :>> baseCase;`` carries the redefinition in the include's
own prefix, which the shorthand used to drop, so the dumped model silently
re-included the base case.  ``UseCaseUsage`` now keeps the reference and dumps
it, in both the shorthand and the long form.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    use case baseCase { subject device; actor technician; }
    use case nextCase :> baseCase;
    part baseSite { include baseCase; }
    part nextSite :> baseSite { include nextCase :>> baseCase; }
}
"""


def _include_line(model) -> str:
    lines = [
        line.strip()
        for line in model.dump().splitlines()
        if "include" in line and "nextCase" in line
    ]
    return lines[0]


@pytest.mark.parametrize(
    "declaration",
    ["include nextCase", "include use case localCase references nextCase"],
)
def test_redefinition_survives_the_dump(declaration):
    model = sp.loads(SOURCE.replace("include nextCase", declaration))
    assert _include_line(model).endswith("nextCase :>> baseCase;")


def test_include_is_clean():
    issues = sp.analyze(sp.loads(SOURCE), style_checks=False)
    assert [(i.code, i.reference) for i in issues.errors] == []
