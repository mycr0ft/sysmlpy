"""Regression tests for issue #58.

An expression body that arrives as free-form text was offered to the symbol
table verbatim, so every name inside it stayed unresolved.
"""

from __future__ import annotations

import sysmlpy

TEMPLATE = """package ExampleX {
    private import ScalarValues::*;
    part def ATypeX;
    part def BTypeX;
    part def ContainerX { ref item entriesX [*] : Metaobjects::Metaobject = EXPR; }
}
"""

UNRESOLVED = "UNRESOLVED_EXPRESSION_IDENTIFIER"


def _unresolved(expression: str) -> list[str]:
    model = sysmlpy.loads(TEMPLATE.replace("EXPR", expression))
    return [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == UNRESOLVED
    ]


def test_metadata_of_a_declared_part_resolves():
    assert _unresolved("ATypeX.metadata") == []


def test_a_sequence_of_metadata_accesses_resolves():
    assert _unresolved("(ATypeX.metadata, BTypeX.metadata)") == []


def test_a_missing_metadata_base_is_reported_alone():
    assert _unresolved("(ATypeX.metadata, MissingX.metadata)") == ["MissingX"]


def test_keywords_inside_a_conditional_are_not_offered_as_references():
    source = """package ExampleX {
        private import ScalarValues::*;
        part def ATypeX;
        attribute nX : ScalarValues::Integer = if true ? 1 else ATypeX.metadata;
    }"""
    issues = sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)
    assert [
        issue.reference for issue in issues if issue.code == UNRESOLVED
    ] == []


def test_an_undeclared_name_inside_a_conditional_is_still_reported():
    source = """package ExampleX {
        private import ScalarValues::*;
        attribute nX : ScalarValues::Integer = if true ? 1 else missingX;
    }"""
    issues = sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)
    assert [
        issue.reference for issue in issues if issue.code == UNRESOLVED
    ] == ["missingX"]
