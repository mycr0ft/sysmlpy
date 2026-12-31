"""Issue #351: a qualified subsetting must not hide an inherited attribute.

``part replica :> Catalog::original`` resolved the supertype, but the
specialization name list kept the raw ``Catalog::original`` string, so the
descent into the supertype's features never happened and
``attribute :>> sampleCount`` was reported as an undefined symbol.  The
unqualified spelling worked, which made the defect look order dependent.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    part def Module { attribute sampleCount; }
    package Catalog { part original : Module; }
    private import Catalog::original;
    part replica :> Catalog::original { attribute :>> sampleCount; }
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


@pytest.mark.parametrize("target", ["Catalog::original", "original"])
def test_inherited_attribute_resolves(target):
    text = SOURCE.replace(":> Catalog::original", f":> {target}")
    assert _errors(text) == []


def test_unknown_redefinition_still_reports():
    text = SOURCE.replace(":>> sampleCount", ":>> notAFeature")
    assert _errors(text)
