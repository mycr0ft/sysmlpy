"""#300: check_constraints() returns false verdicts when a calculation updates a local variable."""

import pytest

import sysmlpy as sp

MODEL = """
package P {
    calc def Total {
        return : ScalarValues::Integer;
        attribute n : ScalarValues::Integer := 0;
        for i in (2, 3) { assign n := n + i; }
        n
    }
    assert constraint correct { Total() == 5 }
    assert constraint stale { Total() == 0 }
}
"""


def _body(statements):
    return sp.loads(
        "package P { calc def C {"
        " return : ScalarValues::Integer; %s } }" % statements
    )


def test_calc_loop_assignment_is_applied():
    m = sp.loads(MODEL)
    assert not [i for i in sp.analyze(m, style_checks=False) if i.severity == "error"]
    assert sp.evaluate_calculation(m, "Total") == 5


def test_no_definite_verdict_from_stale_initializer():
    m = sp.loads(MODEL)
    by_name = {r.qualified_name: r for r in sp.check_constraints(m).results}
    assert by_name["P::correct"].value is True
    assert by_name["P::stale"].value is False


def test_sequential_statements_see_earlier_ones():
    m = _body(
        "attribute n : ScalarValues::Integer := 0;"
        " assign n := 1; assign n := n + 1; n"
    )
    assert sp.evaluate_calculation(m, "C") == 2


def test_assignment_to_local_without_initializer():
    m = _body("attribute n : ScalarValues::Integer; assign n := 4; n")
    assert sp.evaluate_calculation(m, "C") == 4


def test_loop_body_sees_the_loop_variable():
    m = _body(
        "attribute n : ScalarValues::Integer := 1;"
        " for i in (2, 3, 4) { assign n := n * i; } n"
    )
    assert sp.evaluate_calculation(m, "C") == 24


def test_unexecutable_statement_is_reported_not_skipped():
    # A statement that cannot be executed must not fall through to the
    # stale local value: the evaluation fails instead of guessing.
    m = _body(
        "attribute n : ScalarValues::Integer := 0;"
        " while n < 3 { assign n := n + 1; } n"
    )
    with pytest.raises(sp.evaluator.UnsupportedExpressionError) as exc:
        sp.evaluate_calculation(m, "C")
    assert "WhileLoopNode" in str(exc.value)
