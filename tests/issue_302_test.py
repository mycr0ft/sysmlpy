"""#302: sequence indexing xs#(1) reported as an unknown name."""
import pytest

import sysmlpy as sp

MODEL = """
package P {
    calc def Head {
        in xs : ScalarValues::Integer[1..*] ordered nonunique;
        return : ScalarValues::Integer;
        xs#(1)
    }
    calc def Second {
        in xs : ScalarValues::Integer[1..*] ordered nonunique;
        return : ScalarValues::Integer;
        xs#(2)
    }
    assert constraint check { Head((8, 3)) == 8 }
    assert constraint check2 { Second((8, 3)) == 3 }
}
"""


def _body(expression):
    return sp.loads(
        "package P { calc def C { in xs : ScalarValues::Integer[1..*]"
        " ordered nonunique; return : ScalarValues::Integer; %s } }"
        % expression
    )


def test_one_based_indexing():
    m = sp.loads(MODEL)
    assert sp.evaluate_calculation(m, "Head", args=[[8, 3]]) == 8
    assert sp.evaluate_calculation(m, "Second", args=[[8, 3]]) == 3


def test_indexing_not_reported_as_unknown_name():
    m = sp.loads(MODEL)
    for r in sp.check_constraints(m).results:
        assert "Unknown name 'xs#" not in (r.error or ""), r.error


def test_last_element_of_a_longer_sequence():
    assert sp.evaluate_calculation(_body("xs#(3)"), "C",
                                   args=[[4, 5, 6]]) == 6


def test_out_of_range_index_is_an_error():
    with pytest.raises(sp.evaluator.EvaluationError) as exc:
        sp.evaluate_calculation(_body("xs#(3)"), "C", args=[[8, 3]])
    assert "#(3)" in str(exc.value)
    assert "out of range" in str(exc.value)


def test_index_zero_is_an_error():
    with pytest.raises(sp.evaluator.EvaluationError) as exc:
        sp.evaluate_calculation(_body("xs#(0)"), "C", args=[[8, 3]])
    assert "one-based" in str(exc.value)


def test_non_sequence_operand_is_an_error():
    m = sp.loads("package P { calc def C {"
                 " attribute v : ScalarValues::Integer := 5;"
                 " return : ScalarValues::Integer; v#(1) } }")
    with pytest.raises(sp.evaluator.EvaluationError) as exc:
        sp.evaluate_calculation(m, "C")
    assert "sequence operand" in str(exc.value)


def test_index_of_a_literal_sequence():
    m = sp.loads("package P { calc def C {"
                 " return : ScalarValues::Integer; (1, 2)#(1) } }")
    assert sp.evaluate_calculation(m, "C") == 1


def test_index_of_a_bound_feature():
    m = sp.loads("""
        package P {
            part box { attribute xs : ScalarValues::Integer[2] ordered
                nonunique := (7, 9); }
            calc def First { return : ScalarValues::Integer; box.xs#(1) }
            calc def Last { return : ScalarValues::Integer; box.xs#(2) }
        }
    """)
    assert sp.evaluate_calculation(m, "First") == 7
    assert sp.evaluate_calculation(m, "Last") == 9


def test_index_inside_a_comparison():
    # The index primary must stay a primary: when the emitter gave up on
    # the suffix, the whole expression came back as one feature
    # reference named "xs#(1) == 8", so the constraint had no verdict.
    m = sp.loads("""
        package P {
            attribute xs : ScalarValues::Integer[2] ordered
                nonunique := (8, 3);
            part box { attribute ys : ScalarValues::Integer[2] ordered
                nonunique := (7, 9); }
            assert constraint c1 { xs#(1) == 8 }
            assert constraint c2 { xs#(2) == 3 }
            assert constraint c3 { box.ys#(2) == 9 }
            assert constraint c4 { xs#(3) == 8 }
        }
    """)
    got = {r.qualified_name: r for r in sp.check_constraints(m).results}
    assert got["P::c1"].value is True
    assert got["P::c2"].value is True
    assert got["P::c3"].value is True
    assert got["P::c4"].value is None
    assert "out of range" in got["P::c4"].error
