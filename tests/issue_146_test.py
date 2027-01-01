"""Issue #146: a requirement usage redefining an attribute its type declares.

``requirement def R`` stores its body members in ``RequirementBody.items``
(not ``children``), so ``SymbolTable._extract_features`` returned an empty
set for the definition and the redefinition ``attribute :>> a`` inside a
usage of ``R`` reported UNDEFINED_SYMBOL. The part-def equivalent was clean.
"""

import sysmlpy


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


SRC = """package P {
    requirement def R { attribute a; }
    requirement r : R { attribute :>> a; }
}"""


def test_requirement_attribute_visible_in_model():
    model = sysmlpy.loads(SRC)
    assert [c.name for c in model.find("R")[0].children] == ["a"]


def test_redefinition_of_declared_attribute_resolves():
    errors = _errors(SRC)
    assert errors == [], errors


def test_misspelled_redefinition_target_still_flagged():
    src = """package P {
        requirement def R { attribute a; }
        requirement r : R { attribute :>> missingX; }
    }"""
    errors = _errors(src)
    assert ("UNDEFINED_SYMBOL", "missingX") in errors, errors


def test_part_def_control_still_clean():
    src = """package P {
        part def R { attribute a; }
        part r : R { attribute :>> a; }
    }"""
    assert _errors(src) == []
