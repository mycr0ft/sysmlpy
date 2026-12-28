"""Issue #256: ``OccurrenceFunctions::isDuring`` is recognized, not evaluated.

The evaluator has no builtin for ``isDuring`` and used to report the library
function as "Unknown function", which contradicted semantic analysis (the
function is declared in the bundled ``OccurrenceFunctions`` kernel package).
Since v0.113.1 the kernel package members are recognized: both spellings
agree, the diagnostic names the package, and arity is checked against the
declaration.  The temporal-containment semantics themselves are not
asserted here; a bare ``part`` carries no temporal information, so an
unevaluable verdict is correct for this fixture — the diagnostic wording
was not.
"""

import sysmlpy as sp

MODEL = """package P {
    private import OccurrenceFunctions::*;
    part p;
    assert constraint c { isDuring(p) }
}
"""

QUALIFIED = MODEL.replace("c { isDuring(p) }",
                          "c { OccurrenceFunctions::isDuring(p) }")


def _results(text):
    return sp.check_constraints(sp.loads(text)).results


def test_isduring_not_reported_as_unknown_function():
    for text in (MODEL, QUALIFIED):
        for result in _results(text):
            assert result.error is not None
            assert "Unknown function" not in result.error


def test_qualified_and_imported_forms_agree():
    bare = [(r.value, r.reason) for r in _results(MODEL)]
    qualified = [(r.value, r.reason) for r in _results(QUALIFIED)]
    assert bare == qualified


def test_diagnostic_names_the_kernel_function():
    for text in (MODEL, QUALIFIED):
        for result in _results(text):
            assert "OccurrenceFunctions::isDuring" in result.error


def test_arity_mismatch_names_the_declared_arity():
    # Three operands, not two: since v0.119.0 the two-operand isDuring(a, b)
    # is a documented sysmlpy extension (#295), so the smallest call the
    # declaration rejects is now three arguments. What #256 guards is
    # unchanged: the message quotes the declared arity and names the
    # declaring package instead of blaming an unknown function.
    for text in (MODEL.replace("isDuring(p)", "isDuring(p, p, p)"),
                 QUALIFIED.replace("isDuring(p)", "isDuring(p, p, p)")):
        for result in _results(text):
            assert result.error is not None
            assert "takes 1 argument(s)" in result.error
            assert "OccurrenceFunctions" in result.error


def test_other_packages_are_still_unknown_functions():
    text = MODEL.replace("isDuring(p)", "Other::isDuring(p)")
    for result in _results(text):
        assert "Unknown function" in result.error


def test_sibling_occurrence_functions_are_recognized_too():
    text = MODEL.replace("isDuring(p)", "create(p)")
    for result in _results(text):
        assert result.error is not None
        assert "Unknown function" not in result.error
        assert "OccurrenceFunctions::create" in result.error


def test_model_calc_still_shadows_the_kernel_function():
    text = """package P {
    private import OccurrenceFunctions::*;
    calc def isDuring { in x : Integer; return : Boolean = x > 1; }
    assert constraint c { isDuring(5) }
    assert constraint d { P::isDuring(0) }
}
"""
    results = _results(text)
    assert [(r.value, r.error) for r in results] == [(True, None), (False, None)]

