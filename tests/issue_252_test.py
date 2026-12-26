"""Issue #252: sequence/collection evaluation in both spellings.

#263 made the evaluator handle collection literals and ``->`` operator
chains glued by the visitor.  #252 closes the remaining spellings: the
same sequence operations reached as library function calls (``sum(pair)``,
``size(xs)``, ``includes(xs, x)``, ``SequenceFunctions::sum(...)``)
evaluate through the same operator handlers, and malformed calls keep a
specific UNSUPPORTED_EVALUATION diagnostic.  In no state does the text
resolve as "unknown name".
"""
import sysmlpy


SRC = """package P {
    private import ScalarValues::*;
    private import ControlFunctions::*;
    private import NumericalFunctions::*;
    attribute pair : Integer[*] = (1, 2);
    attribute xs : Integer[*] = 1;
    attribute total = xs->select { in x : Integer; x > 0 }->collect { in x : Integer; x * 2 }->sum();
    assert constraint a { sum(pair) == 3 }
    assert constraint b { total == 2 }
}"""


def test_collections_evaluate_in_both_spellings():
    """#252: sum(pair) reaches the same handler as the -> chain."""
    results = sysmlpy.check_constraints(sysmlpy.loads(SRC)).results
    assert len(results) == 2
    by_name = {result.qualified_name: result for result in results}
    # #263: glued chain text evaluates (scalar xs -> [1] -> [2] -> 2).
    assert by_name["P::b"].value is True
    # #252: the function-call spelling of the same reduction.
    assert by_name["P::a"].value is True
    assert by_name["P::a"].reason is None
    for result in results:
        assert "Unknown name" not in (result.error or "")


def test_library_collection_function_forms():
    model = sysmlpy.loads("""package P {
        private import ScalarValues::*;
        private import SequenceFunctions::*;
        private import CollectionFunctions::*;
        attribute pair : Integer[*] = (1, 2);
        attribute xs : Integer[*] = 1;
        assert constraint a { size(xs) == 1 }
        assert constraint b { isEmpty(pair) == false }
        assert constraint c { includes(pair, 2) }
        assert constraint d { excludes(pair, 9) }
        assert constraint e { SequenceFunctions::sum(pair) == 3 }
    }""")
    report = sysmlpy.check_constraints(model)
    assert not report.errored
    for result in report.results:
        assert result.value is True, (result.qualified_name, result.error)
        assert result.reason is None


def test_wrong_arity_keeps_specific_unsupported_diagnostic():
    """A malformed call is unsupported-evaluation, not unknown-function."""
    model = sysmlpy.loads("""package P {
        private import ScalarValues::*;
        attribute pair : Integer[*] = (1, 2);
        assert constraint a { sum() }
        assert constraint b { sum(pair, 7) == 3 }
    }""")
    for result in sysmlpy.check_constraints(model).results:
        assert result.reason == sysmlpy.ConstraintResult.UNSUPPORTED_EVALUATION
        assert "Unknown function" not in (result.error or "")
        assert "'sum'" in (result.error or "")


def test_model_calc_shadows_library_collection_function():
    """#275 rule: a visible model calc of the same name wins."""
    model = sysmlpy.loads("""package P {
        private import ScalarValues::*;
        attribute xs : Integer[*] = 1;
        calc def size { in probe : Integer[*]; return z = 77; }
        assert constraint c { size(xs) == 77 }
    }""")
    result = sysmlpy.check_constraints(model).results[0]
    assert result.value is True
    assert result.reason is None


def test_genuine_unknown_name_still_evaluation_error():
    """Negative control: a misspelled name is a resolution failure."""
    model = sysmlpy.loads("""package P {
        private import ScalarValues::*;
        attribute xs : Integer[*] = 1;
        assert constraint c { xss->sum() == 2 }
    }""")
    result = sysmlpy.check_constraints(model).results[0]
    assert result.reason == sysmlpy.ConstraintResult.EVALUATION_ERROR
    assert "Unknown name" in (result.error or "")
