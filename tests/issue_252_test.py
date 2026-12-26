"""Issue #252 / #263: glued collection text is not an unknown name.

Issue #263 made the evaluator evaluate collection literals and sequence
operator chains, so those constraints now pass; the ``sum(pair)``
member-call form remains diagnosed as UNSUPPORTED_EVALUATION.  In both
states the text never resolves as "unknown name".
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


def test_collections_report_unsupported_not_unknown_name():
    results = sysmlpy.check_constraints(sysmlpy.loads(SRC)).results
    assert len(results) == 2
    by_name = {result.qualified_name: result for result in results}
    # #263: glued chain text evaluates (scalar xs -> [1] -> [2] -> 2).
    evaluated = by_name["P::b"]
    assert evaluated.value is True
    assert evaluated.reason is None
    # The sum(pair) member-call form is still outside the evaluator.
    member_call = by_name["P::a"]
    assert member_call.reason == sysmlpy.ConstraintResult.UNSUPPORTED_EVALUATION
    for result in results:
        assert "Unknown name" not in (result.error or "")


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
