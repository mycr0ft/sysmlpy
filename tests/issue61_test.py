"""Regression tests for issue #61.

``modeX::warmX`` was rejected while ``ModeX::warmX`` resolved: the qualifier is
an attribute typed by the enumeration, and a leaf usage owns no scope of its
own, so the ``::`` descent stopped instead of continuing through its typing.
"""

from __future__ import annotations

import sysmlpy

TEMPLATE = """package ExampleX {
    enum def ModeX { warmX; coolX; }
    part def HolderX { attribute modeX : ModeX default VALUE; }
}
"""

TYPO_CONTROL = """package ExampleX {
    enum def ModeX { warmX; coolX; }
    enum def OtherX { absentX; }
    part def HolderX { attribute modeX : ModeX default modeX::absentX; }
}
"""


def _unresolved(source: str) -> list[str]:
    return [
        issue.reference
        for issue in sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)
        if issue.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]


def test_enumeration_value_through_the_typed_usage_resolves():
    assert _unresolved(TEMPLATE.replace("VALUE", "modeX::warmX")) == []


def test_enumeration_value_through_the_definition_still_resolves():
    assert _unresolved(TEMPLATE.replace("VALUE", "ModeX::warmX")) == []


def test_missing_variant_through_the_usage_is_reported():
    assert _unresolved(TEMPLATE.replace("VALUE", "modeX::absentX")) == [
        "modeX::absentX"
    ]


def test_missing_variant_through_the_definition_is_reported():
    assert _unresolved(TEMPLATE.replace("VALUE", "ModeX::absentX")) == [
        "ModeX::absentX"
    ]


def test_a_variant_of_an_unrelated_enumeration_does_not_resolve():
    assert _unresolved(TYPO_CONTROL) == ["modeX::absentX"]
