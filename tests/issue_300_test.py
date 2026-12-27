"""#300: check_constraints() returns false verdicts when a calculation updates a local variable."""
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


def test_calc_loop_assignment_is_applied():
    m = sp.loads(MODEL)
    assert not [i for i in sp.analyze(m, style_checks=False) if i.severity == "error"]
    assert sp.evaluate_calculation(m, "Total") == 5


def test_no_definite_verdict_from_stale_initializer():
    m = sp.loads(MODEL)
    by_name = {r.qualified_name: r for r in sp.check_constraints(m).results}
    assert by_name["P::correct"].value is True
    assert by_name["P::stale"].value is False
