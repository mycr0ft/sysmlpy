"""#277: the single-value guard must cover unbounded and bare multiplicities."""

import sysmlpy as sp

SOURCE = """
package P {
    action def StepX;
    action def Example {
        action a : StepX [1];
        action b : StepX [BOUND];
        assert constraint eq { a == Example::b }
        assert constraint ne { a != Example::b }
        assert constraint bare { a == b }
    }
}
"""


def _results(bound):
    model = sp.loads(SOURCE.replace("BOUND", bound))
    return {
        r.qualified_name.split("::")[-1]: r
        for r in sp.check_constraints(model).results
    }


def test_unbounded_multiplicity_is_not_a_single_value():
    for bound in ("2..*", "*"):
        results = _results(bound)
        for name in ("eq", "ne", "bare"):
            assert results[name].value is None, (bound, name)
            assert results[name].reason == "EVALUATION_ERROR", (bound, name)


def test_bare_name_gets_same_guard_as_qualified_name():
    results = _results("2..3")
    for name in ("eq", "ne", "bare"):
        assert results[name].value is None, name
        assert results[name].reason == "EVALUATION_ERROR", name


def test_single_valued_multiplicity_stays_evaluable():
    results = _results("1")
    assert results["eq"].value is False
    assert results["ne"].value is True
