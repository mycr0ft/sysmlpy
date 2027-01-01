"""Issue #147: qualified subsetting target into a standard-library package.

``attribute x :> ISQBase::length;`` names a package-qualified library
feature. ``_check_feature_chaining_compatible`` only skipped package
prefixes it could find via ``symtab.lookup``, which misses library
namespaces, so the first segment was chain-checked as a feature of the
context type and failed INCOMPATIBLE_FEATURE_CHAIN.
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
    requirement def R { attribute x :> ISQBase::length; }
}"""


def test_library_qualified_subsetting_clean():
    errors = _errors(SRC)
    assert errors == [], errors


def test_misspelled_target_still_undefined_symbol():
    src = """package P {
        requirement def R { attribute x :> ISQBase::missingX; }
    }"""
    errors = _errors(src)
    assert ("UNDEFINED_SYMBOL", "ISQBase::missingX") in errors, errors


def test_misspelled_target_not_chain_error():
    src = """package P {
        requirement def R { attribute x :> ISQBase::missingX; }
    }"""
    errors = _errors(src)
    assert not any(code == "INCOMPATIBLE_FEATURE_CHAIN" for code, _ in errors), errors
