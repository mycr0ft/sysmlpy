"""#301: evaluate_calculation() treats a local assignment as the result of a calculation."""

import pytest

import sysmlpy as sp

MODEL = """
package P {
    calc def Example {
        return : ScalarValues::Integer;
        attribute scratch : ScalarValues::Integer := 0;
        assign scratch := 7;
    }
    assert constraint check { Example() == 7 }
}
"""


def test_assignment_is_not_the_result_expression():
    m = sp.loads(MODEL)
    with pytest.raises(sp.evaluator.UnsupportedExpressionError):
        sp.evaluate_calculation(m, "Example")


def test_assertion_stays_unevaluated():
    m = sp.loads(MODEL)
    assert sp.check_constraints(m).results[0].value is None


def test_loop_assignment_is_not_the_result_expression():
    m = sp.loads("""
package P {
    calc def Loop {
        return : ScalarValues::Integer;
        attribute scratch : ScalarValues::Integer := 0;
        for i in (2, 3) { assign scratch := scratch + i; }
    }
    assert constraint c { Loop() == 0 }
}
""")
    assert sp.check_constraints(m).results[0].value is None
