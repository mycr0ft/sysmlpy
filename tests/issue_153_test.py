"""Issue #153: package-qualified subsetting resolves, and diagnostics are not duplicated.

Two defects: the subsetting walk visited each definition twice (once under
``P::R`` and once under ``R``), emitting the same diagnostic twice; and a
qualified target like ``Q::sizeX`` was reduced to its leaf ``sizeX`` before
lookup, so a valid package-member reference was flagged
INCOMPATIBLE_SUBSETTING. Qualified targets now resolve through model member
scopes, the definition index at every split point, and library member tables
before the leaf-only fallback.
"""
import sysmlpy


SRC_QUALIFIED_OK = """package Q { attribute sizeX; }
package P {
    part def R { attribute x :> Q::sizeX; }
}"""

SRC_QUALIFIED_BAD = """package Q { attribute sizeX; }
package P {
    part def R { attribute x :> Q::missingX; }
}"""

SRC_DEF_TARGET_OK = """package P {
    part def D { attribute sizeX; }
    part def R { attribute x :> D::sizeX; }
}"""

SRC_DEF_TARGET_BAD = """package P {
    part def D { attribute sizeX; }
    part def R { attribute x :> D::missingX; }
}"""


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_package_qualified_subsetting_clean():
    assert _errors(SRC_QUALIFIED_OK) == [], _errors(SRC_QUALIFIED_OK)


def test_misspelled_qualified_target_still_undefined_symbol():
    errors = _errors(SRC_QUALIFIED_BAD)
    assert ("UNDEFINED_SYMBOL", "Q::missingX") in errors, errors


def test_definition_qualified_subsetting_clean():
    assert _errors(SRC_DEF_TARGET_OK) == [], _errors(SRC_DEF_TARGET_OK)


def test_misspelled_definition_qualified_target_flagged():
    errors = _errors(SRC_DEF_TARGET_BAD)
    assert any(
        code == "INCOMPATIBLE_SUBSETTING" and "D::missingX" in ref
        for code, ref in errors
    ), errors


def test_no_duplicate_subsetting_diagnostics():
    errors = _errors(SRC_QUALIFIED_BAD)
    incompatible = [e for e in errors if e[0] == "INCOMPATIBLE_SUBSETTING"]
    assert len(incompatible) == len({(c, r) for c, r in incompatible}), errors
