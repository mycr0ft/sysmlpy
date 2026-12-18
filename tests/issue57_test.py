"""Regression tests for issue #57.

``x.metadata`` was flattened into a qualified name, so the accessor reported a
plain feature chain and ``dump()`` lost the suffix on re-parse.
"""

from __future__ import annotations

import sysmlpy

PREFIX = """package ExampleX {
    private import ScalarValues::*;
    part def WidgetX;
    calc def matchesX { in pX; in qX; return : ScalarValues::Boolean; pX == qX }
    calc def CheckX { in xArg; return resultX; """

EXPECTED = {
    "WidgetX.metadata": "WidgetX.metadata",
    "xArg == WidgetX.metadata": "xArg == WidgetX.metadata",
    "matchesX(xArg, WidgetX.metadata)": "matchesX(xArg, WidgetX.metadata)",
}


def _body(text: str) -> str:
    tail = text.split("return resultX;", 1)[1].split("}", 1)[0]
    return "".join(tail.split())


def test_metadata_access_survives_the_round_trip():
    for expression, expected in EXPECTED.items():
        saved = sysmlpy.loads(PREFIX + expression + " } }").dump()
        assert _body(saved) == "".join(expected.split()), expression


def test_metadata_access_survives_a_second_round_trip():
    for expression, expected in EXPECTED.items():
        saved = sysmlpy.loads(PREFIX + expression + " } }").dump()
        again = sysmlpy.loads(saved).dump()
        assert _body(again) == "".join(expected.split()), expression


def test_metadata_access_is_still_resolved_after_the_round_trip():
    for expression in EXPECTED:
        saved = sysmlpy.loads(PREFIX + expression + " } }").dump()
        issues = sysmlpy.analyze(sysmlpy.loads(saved), style_checks=False)
        unresolved = [
            issue.reference
            for issue in issues
            if issue.code in {"UNRESOLVED_EXPRESSION_IDENTIFIER", "UNDEFINED_SYMBOL"}
        ]
        assert unresolved == [], (expression, unresolved)


def test_a_missing_metadata_base_is_reported():
    source = PREFIX + "MissingX.metadata } }"
    issues = sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)
    assert [
        issue.reference
        for issue in issues
        if issue.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ] == ["MissingX"]
