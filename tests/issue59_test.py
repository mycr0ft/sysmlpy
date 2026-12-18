"""Regression tests for issue #59.

Grammar-only declarations (requirement attributes, calculation inputs and
return parameters) were never indexed in their lexical scope, so every
reference to them came back as UNRESOLVED_EXPRESSION_IDENTIFIER.
"""

from __future__ import annotations

import sysmlpy

SOURCE = """package ExampleX {
    private import ScalarValues::*;
    requirement def BoundX {
        attribute lowX : Real;
        attribute highX : Real;
        require constraint { lowX <= highX }
    }
    calc def TotalX {
        in alphaX : Real;
        in betaX : Real;
        return : Real;
        alphaX + betaX
    }
    part def FilterX {
        calc checkX { in tokenX : Boolean; return : Boolean; }
    }
    part instanceX : FilterX { calc :>> checkX { tokenX } }
}"""

GUARD = """package ExampleY {
    private import ScalarValues::*;
    calc def OneX { in alphaX : Real; return : Real; alphaX }
    calc def TwoX { in betaX : Real; return : Real; alphaX }
}"""


def _unresolved(source: str) -> list[str]:
    issues = sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)
    return sorted(i.reference for i in issues if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER")


def test_requirement_attributes_resolve_in_their_constraint() -> None:
    assert _unresolved(SOURCE) == []


def test_unknown_identifier_is_still_reported() -> None:
    assert _unresolved(SOURCE.replace("<= highX", "<= missingX")) == ["missingX"]


def test_calc_parameters_resolve_in_the_result_expression() -> None:
    source = """package ExampleZ {
        private import ScalarValues::*;
        calc def TotalX { in alphaX : Real; in betaX : Real; return : Real; alphaX + betaX }
    }"""
    assert _unresolved(source) == []


def test_redefined_calc_usage_sees_inherited_parameter() -> None:
    source = """package ExampleZ {
        private import ScalarValues::*;
        part def FilterX { calc checkX { in tokenX : Boolean; return : Boolean; } }
        part instanceX : FilterX { calc :>> checkX { tokenX } }
    }"""
    assert _unresolved(source) == []


def test_parameters_do_not_leak_across_calculations() -> None:
    assert _unresolved(GUARD) == ["alphaX"]


def test_nested_namespace_members_do_not_leak_into_the_parent() -> None:
    source = """package ExampleY {
        package innerY { part def PartY; }
        package otherY { part holderY : PartY; }
    }"""
    issues = sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)
    assert any(
        i.code == "UNDEFINED_SYMBOL" and "PartY" in i.message for i in issues
    )
