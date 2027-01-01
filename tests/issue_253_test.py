"""Issue #253: analyze() must resolve identifiers inside analysis bodies.

``analysis`` and ``analysis def`` bodies ride a loader gap — their CaseBody
members never load as child elements — so the expression-identifier
collector must harvest the case's own grammar.  Every unresolved name a
``part`` body reports must also be reported in the two analysis forms.
"""

import pytest
import sysmlpy

BODY = (
    "attribute a = 1;"
    " attribute b = (a, missing);"
    " assert constraint c { typo > 0 }"
)


def _unresolved(model):
    return sorted(
        i.reference
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    )


@pytest.mark.parametrize("kind", ["analysis", "analysis def"])
def test_unresolved_identifiers_reported_in_analysis_body(kind):
    model = sysmlpy.loads(f"package P {{\n    {kind} A {{\n        {BODY}\n    }}\n}}")
    errors = [
        i
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]
    refs = sorted(i.reference for i in errors)
    assert refs == ["missing", "typo"], [i.message for i in errors]


def test_analysis_def_reports_unresolved_body_identifier():
    # `analysis def` form is held to the same standard: the sibling feature
    # `a` resolves (declared in the same body), the unknown does not.
    model = sysmlpy.loads(
        "package P {\n"
        "    analysis def AD {\n"
        "        attribute a = 1;\n"
        "        attribute q = ghost_only;\n"
        "    }\n"
        "}"
    )
    assert _unresolved(model) == ["ghost_only"]


def test_unresolved_identifier_only_in_body_is_reported():
    # The name is referenced exclusively inside the analysis body — no
    # package-level declaration shadows or explains it.
    model = sysmlpy.loads(
        "package P {\n"
        "    analysis A {\n"
        "        attribute q = body_only_unknown;\n"
        "    }\n"
        "}"
    )
    assert _unresolved(model) == ["body_only_unknown"]


def test_resolved_by_import_does_not_report():
    # An imported symbol is visible inside the analysis body and must NOT
    # be reported; a sibling unresolved name must still be.
    model = sysmlpy.loads(
        "package P {\n"
        "    package Q { attribute w9 = 5; }\n"
        "    private import Q::*;\n"
        "    analysis A {\n"
        "        attribute b = (w9, missing2);\n"
        "    }\n"
        "}"
    )
    assert _unresolved(model) == ["missing2"]


def test_part_control_still_reports_both():
    model = sysmlpy.loads(f"package P {{\n    part A {{\n        {BODY}\n    }}\n}}")
    errors = [
        i
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]
    assert sorted(i.reference for i in errors) == ["missing", "typo"]
