"""Issue #252: unsupported collection/sequence forms are not unknown names."""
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
    for result in results:
        assert result.reason == sysmlpy.ConstraintResult.UNSUPPORTED_EVALUATION, (
            result.reason, result.error)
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
