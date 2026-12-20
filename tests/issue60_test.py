"""Regression tests for issue #60.

A declared subject was invisible inside its own requirement, a performed
action lost the type of the action it performs, and every expression of a
child requirement was reported twice (once by the child, once by the parent).
"""

from __future__ import annotations

import sysmlpy
from sysmlpy.semantic import SemanticAnalyzer

TEMPLATE = """package ExampleX {
    private import ScalarValues::*;
    action def ReadingX { attribute amountX : Real; }
    part def MeterX {
        attribute limitX : Real;
        perform action sampleX : ReadingX;
    }
    requirement outerX {
        subject unitX : MeterX;
        requirement innerX { attribute resultX : Real = EXPR; }
    }
}
"""

CONTROL_TEMPLATE = """package ExampleX {
    private import ScalarValues::*;
    action def ReadingX { attribute amountX : Real; }
    part def MeterX {
        attribute limitX : Real;
        perform action sampleX : ReadingX;
    }
    part def OuterX {
        part unitX : MeterX;
        part resultX : Real = EXPR;
    }
}
"""


def _unresolved(template: str, expr: str) -> list[tuple[str, str]]:
    model = sysmlpy.loads(template.replace("EXPR", expr))
    return [
        (issue.element.name, issue.reference)
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]


def test_subject_feature_is_resolved_through_its_type():
    assert _unresolved(TEMPLATE, "unitX.limitX") == []


def test_subject_feature_is_resolved_through_a_performed_action():
    assert _unresolved(TEMPLATE, "unitX.sampleX.amountX") == []


def test_missing_segment_is_reported_once_by_its_own_owner():
    # One finding, not two: the enclosing requirement must not re-report an
    # expression that belongs to a nested member.  The owner is now the
    # attribute that declares the initializer (`resultX`) rather than the
    # requirement around it, because issue #130 made that attribute a modeled
    # child that carries its own scope; before that it was only reachable
    # through the requirement's grammar, which is what caused the duplicate.
    assert _unresolved(TEMPLATE, "unitX.missingX") == [
        ("resultX", "unitX.missingX")
    ]


def test_part_control_resolves_the_same_paths():
    assert _unresolved(CONTROL_TEMPLATE, "unitX.limitX") == []
    assert _unresolved(CONTROL_TEMPLATE, "unitX.sampleX.amountX") == []


def test_performed_action_keeps_the_type_of_the_action_it_performs():
    model = sysmlpy.loads(TEMPLATE)
    performed = model.find("sampleX")[0]
    analyzer = SemanticAnalyzer()
    assert analyzer._get_element_type(performed) == "ReadingX"
    assert getattr(performed, "_typed_by_name", None) == "ReadingX"


def test_action_definition_body_features_are_indexed():
    model = sysmlpy.loads(TEMPLATE)
    analyzer = SemanticAnalyzer()
    from sysmlpy.semantic import SymbolTable

    symtab = SymbolTable()
    symtab.build_from_model(model, None)
    assert analyzer._get_feature_type("amountX", "ReadingX", symtab) == "Real"
