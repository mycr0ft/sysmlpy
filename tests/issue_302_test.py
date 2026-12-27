"""#302: sequence indexing xs#(1) reported as an unknown name."""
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


def test_one_based_indexing():
    m = sp.loads(MODEL)
    assert sp.evaluate_calculation(m, "Head", args=[[8, 3]]) == 8
    assert sp.evaluate_calculation(m, "Second", args=[[8, 3]]) == 3


def test_indexing_not_reported_as_unknown_name():
    m = sp.loads(MODEL)
    for r in sp.check_constraints(m).results:
        assert "Unknown name 'xs#" not in (r.error or ""), r.error
